# frozen_string_literal: true

module QueryAtlas
  # Presentation of strata as QueryAtlas's own page shows them.
  module SamplesHelper
    STRATUM_COLORS = { 'head' => '#2f6fd1', 'torso' => '#14857f', 'tail' => '#bf7f1f' }.freeze
    STRATUM_TEXT = {
      'head'  => 'Popular, short, broad searches. Few queries, a lot of traffic each.',
      'torso' => 'Moderately common, more specific searches.',
      'tail'  => 'Rare, long, very specific searches. Each is searched a few times, but there are millions of them.',
    }.freeze

    def stratum_color stratum
      STRATUM_COLORS.fetch(stratum)
    end

    def stratum_badge stratum, muted: false
      tag.span stratum, class: 'badge rounded-pill', style: "background:#{stratum_color(stratum)};#{'opacity:.45' if muted}"
    end

    def share_percent share
      number_to_percentage(share * 100, precision: share.positive? && share < 0.01 ? 2 : 1)
    end

    # A stacked bar of the three strata's shares, labelled where wide enough.
    def strata_bar title, shares
      segments = Population::STRATA.select { |s| shares[s].to_f.positive? }.map do |s|
        tag.div (shares[s] >= 0.06 ? share_percent(shares[s]) : ''),
                class: 'progress-bar fw-semibold', style: "width:#{shares[s] * 100}%;background:#{stratum_color(s)}"
      end
      tag.div(title, class: 'small text-muted') + tag.div(safe_join(segments), class: 'progress mb-2', style: 'height:22px')
    end

    def frequency_range row
      return '–' if row[:queries].zero?

      row[:freq_min] == row[:freq_max] ? number_with_delimiter(row[:freq_min]) : "#{number_with_delimiter(row[:freq_min])}–#{number_with_delimiter(row[:freq_max])}"
    end
  end
end
