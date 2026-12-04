# frozen_string_literal: true

require 'csv'
require 'digest/md5'

module QueryAtlas
  # A query population (one entry per unique query with its frequency), its head / torso / tail
  # strata and seeded samples of it. A port of QueryAtlas's app/core.py (github.com/frutik/QueryAtlas)
  # without DuckDB: the population is held in memory, so it suits uploaded CSV files rather than the
  # 40M-query populations the Python app reads from Parquet.
  #
  # A recipe gives the same rows as the Python app for the same file: random draws rank queries by
  # md5("<seed>:<query>"), and the strata and probability maths are the same.
  class Population
    STRATA = %w[head torso tail].freeze
    METHODS = %w[stratified pps uniform topn].freeze
    QUERY_GUESS = %w[query term search_term final_search_term keyword q].freeze
    FREQ_GUESS = %w[frequency popularity count freq searches n].freeze

    class Error < StandardError; end

    # Columns of a CSV header plus best guesses for the query and frequency columns.
    def self.guess_columns columns
      low = columns.index_by(&:downcase)
      guess = ->(names) { names.lazy.map { |n| low[n] }.find(&:itself) }
      { columns: columns, query_col: guess.call(QUERY_GUESS) || columns.first, freq_col: guess.call(FREQ_GUESS) }
    end

    attr_reader :info, :source

    # source: { query_col:, freq_col: (nil: one row = one search), exclude_junk: }
    def initialize csv_text, source, col_sep: ','
      @source = source
      counts = aggregate(csv_text, source[:query_col], source[:freq_col].presence, col_sep)
      junk = counts.select { |query, _| junk?(query) }
      counts.reject! { |query, _| junk?(query) } if source.fetch(:exclude_junk, true)
      raise Error, 'no queries left after loading' if counts.empty?

      @queries = counts.to_a # [[query, freq], ...]
      @info = { unique_queries: @queries.size, total_frequency: @queries.sum(&:last),
                junk_queries: junk.size, junk_frequency: junk.values.sum,
                junk_excluded: source.fetch(:exclude_junk, true) }
      @byval = by_value
      @keyed = {}
    end

    # ---- strata ---------------------------------------------------------------------------------

    def thresholds cut_head, cut_torso
      raise Error, 'need 0 < head cut < torso cut < 1' unless cut_head.positive? && cut_head < cut_torso && cut_torso < 1

      [ cut_head, cut_torso ].map { |cut| @byval.select { |v| v[:cum_share] >= cut }.pluck(:freq).max.to_i }
    end

    def strata cut_head, cut_torso
      t_head, t_torso = thresholds(cut_head, cut_torso)
      { t_head: t_head, t_torso: t_torso, strata: strata_by_threshold(t_head, t_torso) }
    end

    def strata_by_threshold t_head, t_torso
      groups = @byval.group_by { |v| stratum(v[:freq], t_head, t_torso) }
      STRATA.map do |s|
        rows = groups[s]
        queries = rows&.sum { |v| v[:queries] } || 0
        { stratum: s, freq_min: rows&.pluck(:freq)&.min, freq_max: rows&.pluck(:freq)&.max, queries: queries,
          query_share: queries.fdiv(@info[:unique_queries]),
          traffic_share: (rows&.sum { |v| v[:traffic] } || 0).fdiv(@info[:total_frequency]) }
      end
    end

    # Split size over strata by share; largest remainder so the parts sum to size exactly.
    def self.allocate size, allocation
      total = STRATA.sum { |s| allocation.fetch(s, 0).to_f }
      raise Error, 'allocation shares must sum to more than 0' unless total.positive?

      raw = STRATA.index_with { |s| size * allocation.fetch(s, 0).to_f / total }
      n = raw.transform_values(&:floor)
      by_remainder = STRATA.sort_by { |s| [ -(raw[s] - n[s]), STRATA.index(s) ] }
      by_remainder.first(size - n.values.sum).each { |s| n[s] += 1 }
      n
    end

    # ---- sampling -------------------------------------------------------------------------------

    # sampling: { method:, size:, seed:, allocation: { 'head' => 1, ... } }
    def sample sampling, t_head, t_torso
      method = sampling[:method].to_s
      size = Integer(sampling[:size])
      seed = Integer(sampling[:seed])
      raise Error, "unknown method #{method}" unless METHODS.include?(method)
      raise Error, 'size must be >= 1' if size < 1

      @thresholds = [ t_head, t_torso ]
      notes = []
      rows = case method
             when 'topn'
               notes << 'Top N is deterministic, not a probability sample: no inclusion probabilities.'
               topn(size)
             when 'uniform' then uniform(size, seed)
             when 'stratified' then stratified(size, seed, sampling[:allocation], notes)
             else
               notes << 'PPS = systematic πps sampling in random order: exact inclusion probabilities ' \
                        'π = n·freq/total (capped at 1, taken with certainty). No reserves.'
               pps(size, seed)
             end
      rows.each { |r| r[:n_words] = r[:query].split.size }
      { rows: rows, notes: notes, proposed: rows.count { |r| r[:proposed] } }
    end

    # Same columns and value formats as the Python app's CSV, so the files are interchangeable.
    def self.to_csv rows
      CSV.generate(row_sep: "\n") do |csv|
        csv << %w[query frequency stratum rank proposed inclusion_probability n_words]
        rows.each do |r|
          csv << [ r[:query], r[:frequency], r[:stratum], r[:rank], r[:proposed] ? 'True' : 'False',
                   python_float(r[:inclusion_probability]), r[:n_words] ]
        end
      end
    end

    def self.python_float value
      return nil if value.nil?

      text = value.to_s
      return text unless text.include?('e')

      mantissa, exponent = text.split('e')
      "#{mantissa.delete_suffix('.0')}e#{exponent.start_with?('-') ? '-' : '+'}#{exponent.delete('+-').rjust(2, '0')}"
    end

    private

    # DuckDB's trim: spaces only.
    def aggregate csv_text, query_col, freq_col, col_sep
      counts = Hash.new(0)
      CSV.parse(csv_text, headers: true, col_sep: col_sep) do |row|
        raise Error, "no column #{query_col.inspect}" unless row.key?(query_col)

        query = row[query_col]&.gsub(/\A +| +\z/, '')
        next if query.blank?

        if freq_col
          freq = number(row[freq_col])
          counts[query] += freq if freq
        else
          counts[query] += 1
        end
      end
      counts.select { |_, freq| freq.positive? }
    end

    def number value
      text = value.to_s.strip
      Integer(text, exception: false) || Float(text, exception: false)&.round
    end

    # Not a search intent: single characters (abandoned typing).
    def junk? query
      query.length < 2
    end

    # One entry per frequency value, most frequent first, with cumulative traffic share from the top.
    def by_value
      total = @info[:total_frequency]
      cum = 0
      @queries.group_by(&:last).sort_by { |freq, _| -freq }.map do |freq, group|
        traffic = freq * group.size
        cum += traffic
        { freq: freq, queries: group.size, traffic: traffic, cum_share: cum.fdiv(total) }
      end
    end

    def stratum freq, t_head, t_torso
      if freq >= t_head then 'head'
      elsif freq >= t_torso then 'torso'
      else 'tail'
      end
    end

    # A sample row; strata from the thresholds sample was called with.
    def row query, freq, rank:, proposed:, probability:
      { query: query, frequency: freq, stratum: stratum(freq, *@thresholds), rank: rank,
        proposed: proposed, inclusion_probability: probability }
    end

    # The population in seed order: md5("<seed>:<query>"), then query.
    def keyed seed
      @keyed[seed] ||= @queries.sort_by { |query, _| [ Digest::MD5.hexdigest("#{seed}:#{query}"), query ] }
    end

    def by_frequency
      @by_frequency ||= @queries.sort_by { |query, freq| [ -freq, query ] }
    end

    def topn size
      by_frequency.first(size).each_with_index.map do |(query, freq), i|
        row(query, freq, rank: i + 1, proposed: true, probability: nil)
      end
    end

    # 2 x size in seed order: the first size are proposed, the rest are reserves.
    def uniform size, seed
      pi = [ 1.0, size.fdiv(@info[:unique_queries]) ].min
      keyed(seed).first(2 * size).each_with_index.map do |(query, freq), i|
        row(query, freq, rank: i + 1, proposed: i < size, probability: pi)
      end
    end

    def stratified size, seed, allocation, notes
      alloc = self.class.allocate(size, allocation.presence || STRATA.index_with { 1 })
      sizes = strata_by_threshold(*@thresholds).to_h { |x| [ x[:stratum], x[:queries] ] }
      STRATA.each do |s|
        notes << "#{s}: asked #{alloc[s]}, stratum has only #{sizes[s]}; took all." if alloc[s] > sizes[s]
      end
      by_stratum = keyed(seed).group_by { |_, freq| stratum(freq, *@thresholds) }
      STRATA.select { |s| alloc[s].positive? }.flat_map do |s|
        pi = [ 1.0, alloc[s].fdiv(sizes[s]) ].min
        (by_stratum[s] || []).first(2 * alloc[s]).each_with_index.map do |(query, freq), i|
          row(query, freq, rank: i + 1, proposed: i < alloc[s], probability: pi)
        end
      end
    end

    # Systematic πps sampling over the population in seed order. Queries with n·freq/W >= 1 are
    # taken with certainty first (largest first, re-checking with what is left).
    def pps size, seed
      certain, n_rem, w_rem = certainty_units([ size, @info[:unique_queries] ].min)
      k = n_rem.positive? ? w_rem.to_f / n_rem : 1.0
      start = Digest::MD5.hexdigest("#{seed}:pps-start").to_i(16).fdiv(2**128) * k

      picked = []
      running = 0
      keyed(seed).each_with_index do |(query, freq), g|
        if certain[query]
          picked << [ query, freq, g, 1.0, true ]
          next
        end
        running += freq
        next unless n_rem.positive? && ((running - start) / k).floor > ((running - freq - start) / k).floor

        picked << [ query, freq, g, n_rem * freq / w_rem.to_f, false ]
      end
      picked.sort_by { |_, _, g, _, sure| [ sure ? 0 : 1, g ] }.each_with_index.map do |(query, freq, _, pi), i|
        row(query, freq, rank: i + 1, proposed: true, probability: pi)
      end
    end

    # The queries PPS takes outright, and the sample size and traffic left for the rest.
    def certainty_units size
      n_rem = size
      w_rem = @info[:total_frequency]
      certain = {}
      by_frequency.first(size).each do |query, freq|
        break unless n_rem.positive? && n_rem * freq / w_rem.to_f >= 1

        certain[query] = true
        n_rem -= 1
        w_rem -= freq
      end
      [ certain, n_rem, w_rem ]
    end
  end
end
