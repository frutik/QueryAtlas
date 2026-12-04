# frozen_string_literal: true

# Run from Quepid with the plugin installed (Gemfile.plugins):
#   bin/rails test plugins/quepid-query_atlas/test
require 'test_helper'

# The self-checks of QueryAtlas's tests/test_core.py, plus a cross-check against the Python app.
class QueryAtlasPopulationTest < ActiveSupport::TestCase
  FIXTURES = Pathname.new(__dir__).join('fixtures')
  STRATA = QueryAtlas::Population::STRATA

  # tests/test_core.py's synthetic Zipf-like population.
  ZIPF = ([ 'query,frequency' ] + (1..20_000).map { |i| "query #{i},#{[ 1, 100_000 / i ].max}" } + [ 'x,5', 'b07xyz1234,40' ]).join("\n")
  SOURCE = { query_col: 'query', freq_col: 'frequency', exclude_junk: true }.freeze

  def population(text = ZIPF) = QueryAtlas::Population.new(text, SOURCE)

  def run_sample pop, sampling, cuts = [ 1 / 3r, 2 / 3r ]
    st = pop.strata(*cuts.map(&:to_f))
    [ st, pop.sample(sampling, st[:t_head], st[:t_torso]) ]
  end

  test 'guesses the query and frequency columns' do
    assert_equal({ columns: %w[Term Popularity], query_col: 'Term', freq_col: 'Popularity' },
                 QueryAtlas::Population.guess_columns(%w[Term Popularity]))
    assert_nil QueryAtlas::Population.guess_columns(%w[text other])[:freq_col]
  end

  test 'loads, drops junk and splits traffic into strata' do
    pop = population
    st, s = run_sample(pop, { method: 'stratified', size: 300, seed: 42, allocation: STRATA.index_with { 1 } })

    assert_equal 1, pop.info[:junk_queries]
    assert_equal 20_001, pop.info[:unique_queries]
    assert_equal(20_001, st[:strata].sum { |x| x[:queries] })
    assert_in_delta 1.0, st[:strata].sum { |x| x[:traffic_share] }, 1e-9
    assert_equal 218, s[:proposed]
    assert_equal [ 'head: asked 100, stratum has only 18; took all.' ], s[:notes]
  end

  test 'stratified samples have exact quotas, reserves, and depend on the seed only' do
    pop = population
    sampling = { method: 'stratified', size: 30, seed: 42, allocation: STRATA.index_with { 1 } }
    _, s = run_sample(pop, sampling)
    proposed = s[:rows].select { |r| r[:proposed] }

    assert_equal 30, proposed.size
    STRATA.each { |x| assert_equal(10, proposed.count { |r| r[:stratum] == x }) }
    assert_equal 18 + 20 + 20, s[:rows].size
    assert_equal s[:rows], run_sample(population, sampling).last[:rows]
    assert_not_equal s[:rows], run_sample(pop, sampling.merge(seed: 7)).last[:rows]
    assert_equal({ 'head' => 4, 'torso' => 3, 'tail' => 3 }, QueryAtlas::Population.allocate(10, STRATA.index_with { 1 }))
  end

  test 'PPS selects exactly n with certainty units first' do
    pop = population
    [ 5, 50, 500 ].each do |n|
      rows = run_sample(pop, { method: 'pps', size: n, seed: 42 }).last[:rows]
      assert_equal n, rows.pluck(:query).uniq.size
      assert(rows.all? { |r| r[:inclusion_probability].positive? && r[:inclusion_probability] <= 1 })
      next unless n >= 50

      assert_equal 100_000, rows.pluck(:frequency).max
      assert_in_delta 1.0, rows.first[:inclusion_probability]
    end
  end

  test 'uniform keeps reserves and Top N takes the most frequent' do
    pop = population
    u = run_sample(pop, { method: 'uniform', size: 100, seed: 1 }).last
    assert_equal 100, u[:proposed]
    assert_equal 200, u[:rows].size
    t = run_sample(pop, { method: 'topn', size: 10, seed: 1 }).last
    assert_equal [ 'query 1', 'query 2' ], t[:rows].first(2).pluck(:query)
  end

  test 'gives the same CSV as the Python app for the same recipe' do
    pop = QueryAtlas::Population.new(FIXTURES.join('queries.csv').read, SOURCE)
    expected = JSON.parse(FIXTURES.join('expected.json').read)
    assert_equal expected['info'].symbolize_keys, pop.info

    {
      'stratified' => { method: 'stratified', size: 60, seed: 42, allocation: { 'head' => 1, 'torso' => 2, 'tail' => 3 } },
      'pps'        => { method: 'pps', size: 80, seed: 7 },
      'uniform'    => { method: 'uniform', size: 25, seed: 3 },
      'topn'       => { method: 'topn', size: 15, seed: 1 },
    }.each do |name, sampling|
      st, s = run_sample(pop, sampling, [ 0.3, 0.75 ])
      assert_equal [ expected[name]['t_head'], expected[name]['t_torso'] ], [ st[:t_head], st[:t_torso] ], name
      assert_equal expected[name]['notes'], s[:notes], name
      assert_equal FIXTURES.join("expected_#{name}.csv").read, QueryAtlas::Population.to_csv(s[:rows]), name
    end
  end

  test 'refuses bad cuts, methods and sizes' do
    pop = population
    assert_raises(QueryAtlas::Population::Error) { pop.strata(0.7, 0.3) }
    assert_raises(QueryAtlas::Population::Error) { pop.sample({ method: 'nope', size: 1, seed: 1 }, 10, 1) }
    assert_raises(QueryAtlas::Population::Error) { pop.sample({ method: 'topn', size: 0, seed: 1 }, 10, 1) }
    assert_raises(QueryAtlas::Population::Error) { population("query,frequency\nx,1\n") }
  end
end
