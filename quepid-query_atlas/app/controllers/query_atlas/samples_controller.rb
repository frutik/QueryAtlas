# frozen_string_literal: true

module QueryAtlas
  # Upload a query log, choose head / torso / tail and a sampling method, then download the
  # sample or create a case from it. The upload is kept as an Active Storage blob for a day
  # (the plugin has no tables); every page reads it again and recomputes, so a URL is a recipe.
  class SamplesController < ::ApplicationController
    MAX_UPLOAD = 50.megabytes
    BLOB_PREFIX = 'query_atlas/'
    BLOB_PURPOSE = :query_atlas
    DEFAULTS = { cut_head: 33, cut_torso: 67, method: 'stratified', size: 300, seed: 42,
                 alloc_head: 33, alloc_torso: 33, alloc_tail: 34, docs: 10, exclude_junk: '1' }.freeze

    before_action :load_upload, only: [ :show, :create_case ]

    def show; end

    # The repository's example query set (AmazonQAC, CDLA-Permissive-2.0: the licence goes with the data).
    # shortcut: read from the QueryAtlas checkout around the plugin (git or path installs); a gem
    # released on its own would need to package example/.
    EXAMPLE_DIR = Engine.root.join('../example')
    EXAMPLE_FILES = %w[queryset-stratified-2000-seed42.csv queryset-stratified-2000-seed42.recipe.json LICENSE-DATA.txt].freeze

    def new; end

    def example
      raise ActionController::RoutingError, 'Not Found' unless EXAMPLE_FILES.include?(params[:file])

      send_file EXAMPLE_DIR.join(params[:file])
    end

    def create
      file = params[:file]
      return redirect_to(new_sample_path, alert: 'Choose a CSV or TSV file of queries.') unless file.respond_to?(:read)
      return redirect_to(new_sample_path, alert: 'Only .csv and .tsv files.') unless file.original_filename.to_s.match?(/\.(csv|tsv)\z/i)
      return redirect_to(new_sample_path, alert: "The file is larger than #{MAX_UPLOAD / 1.megabyte} MB.") if file.size > MAX_UPLOAD

      purge_old_uploads
      blob = ActiveStorage::Blob.create_and_upload!(io: file, filename: file.original_filename, content_type: 'text/csv',
                                                    key: "#{BLOB_PREFIX}#{SecureRandom.base36(28)}")
      columns = CSV.parse_line(blob.download.lines.first.to_s, col_sep: col_sep_for(blob)) || []
      guess = Population.guess_columns(columns.compact)
      redirect_to sample_path(blob.signed_id(purpose: BLOB_PURPOSE, expires_in: 1.day),
                              DEFAULTS.merge(query_col: guess[:query_col], freq_col: guess[:freq_col]).merge(recipe_settings))
    end

    def create_case
      return redirect_to(sample_path(params[:id], settings), alert: @error) if @error

      kase = current_user.cases.build(case_name: params[:case_name].presence || "#{@blob.filename.base} sample")
      Case.transaction do
        kase.save!
        @sample[:rows].select { |r| r[:proposed] }.each { |r| kase.queries.create!(query_text: r[:query]) }
      end
      redirect_to main_app.case_core_path(kase), notice: "Created case #{kase.case_name} with #{kase.queries.count} queries."
    end

    private

    def load_upload
      @blob = ActiveStorage::Blob.find_signed(params[:id], purpose: BLOB_PURPOSE)
      return redirect_to(new_sample_path, alert: 'That upload has expired. Upload the file again.') unless @blob&.key&.start_with?(BLOB_PREFIX)

      @settings = settings
      text = @blob.download.dup.force_encoding(Encoding::UTF_8) # frozen when the blob lives in SQLite
      @columns = (CSV.parse_line(text.lines.first.to_s, col_sep: col_sep_for(@blob)) || []).compact
      use_file_columns
      @population = Population.new(text, source, col_sep: col_sep_for(@blob))
      @strata = @population.strata(@settings[:cut_head] / 100.0, @settings[:cut_torso] / 100.0)
      @sample = @population.sample(sampling, @strata[:t_head], @strata[:t_torso])
    rescue Population::Error, ArgumentError, CSV::MalformedCSVError => e
      @error = e.message
    end

    # A recipe made for another file can name columns this one lacks: fall back to the guesses.
    def use_file_columns
      guess = Population.guess_columns(@columns)
      @column_notes = []
      unless @columns.include?(@settings[:query_col])
        @column_notes << "This file has no column #{@settings[:query_col].inspect}; using #{guess[:query_col].inspect} for queries."
        @settings[:query_col] = guess[:query_col]
      end
      return if @settings[:freq_col].blank? || @columns.include?(@settings[:freq_col])

      @column_notes << "This file has no column #{@settings[:freq_col].inspect}; " \
                       "#{guess[:freq_col] ? "using #{guess[:freq_col].inspect}" : 'counting each row as one search'} for frequency."
      @settings[:freq_col] = guess[:freq_col]
    end

    def settings
      ints = [ :cut_head, :cut_torso, :size, :seed, :alloc_head, :alloc_torso, :alloc_tail, :docs ]
      raw = DEFAULTS.merge(params.permit(:query_col, :freq_col, :method, :exclude_junk, *ints).to_h.symbolize_keys)
      raw.merge(ints.index_with { |k| Integer(raw[k].to_s, exception: false) || DEFAULTS[k] })
        .merge(size: Integer(raw[:size].to_s, exception: false)&.clamp(1, 5000) || DEFAULTS[:size])
    end

    def source
      { path: @blob.filename.to_s, query_col: @settings[:query_col], freq_col: @settings[:freq_col].presence,
        exclude_junk: '1' == @settings[:exclude_junk].to_s }
    end

    def sampling
      { method: @settings[:method], size: @settings[:size], seed: @settings[:seed],
        allocation: { 'head' => @settings[:alloc_head], 'torso' => @settings[:alloc_torso], 'tail' => @settings[:alloc_tail] } }
    end

    # Settings from an optional recipe uploaded with the file.
    def recipe_settings
      file = params.fetch(:recipe, nil)
      return {} unless file.respond_to?(:read)

      r = JSON.parse(file.read).deep_symbolize_keys
      alloc = r.dig(:sampling, :allocation) || {}
      total = alloc.values.sum.to_f
      { query_col: r.dig(:source, :query_col), freq_col: r.dig(:source, :freq_col),
        exclude_junk: false == r.dig(:source, :exclude_junk) ? '0' : '1',
        cut_head: (r.dig(:strata, :cut_head).to_f * 100).round, cut_torso: (r.dig(:strata, :cut_torso).to_f * 100).round,
        method: r.dig(:sampling, :method), size: r.dig(:sampling, :size), seed: r.dig(:sampling, :seed) }
        .merge(total.positive? ? %w[head torso tail].to_h { |s| [ :"alloc_#{s}", (alloc[s.to_sym].to_f * 100 / total).round ] } : {})
        .compact
    rescue JSON::ParserError
      {}
    end

    def col_sep_for blob
      blob.filename.extension.casecmp?('tsv') ? "\t" : ','
    end

    # shortcut: uploads live a day; purged when someone uploads again, no scheduled job.
    def purge_old_uploads
      ActiveStorage::Blob.unattached.where('active_storage_blobs.key LIKE ?', "#{BLOB_PREFIX}%")
        .where(created_at: ...1.day.ago).find_each(&:purge_later)
    end
  end
end
