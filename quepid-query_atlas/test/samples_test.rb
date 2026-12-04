# frozen_string_literal: true

require 'test_helper'

class QueryAtlasSamplesTest < ActionDispatch::IntegrationTest
  let(:user) { users(:random) }
  let(:csv) { Rack::Test::UploadedFile.new(Pathname.new(__dir__).join('fixtures/queries.csv'), 'text/csv', original_filename: 'queries.csv') }

  test 'is a page plugin in the sidebar' do
    plugin = Quepid::Plugins.find('query_atlas')
    assert_equal [ :page ], plugin.types
    assert_equal 'quepid-query_atlas', plugin.gem_name

    login_user_for_integration_test user
    get '/plugins/query_atlas'
    assert_response :success
    assert_select '.sidebar a.active[aria-label="Query Atlas"]'
  end

  test 'upload, sample and create a case' do
    location = upload_queries
    assert_includes location, '/plugins/query_atlas/samples/'
    assert_includes location, 'query_col=query'
    assert_includes location, 'freq_col=frequency'

    get location
    assert_response :success
    assert_select '#strata tbody tr', 3
    assert_select '#candidates tbody tr', minimum: 1

    id = location[%r{samples/([^?.]+)}, 1]
    query = Rack::Utils.parse_query(URI(location).query).merge('size' => '12', 'case_name' => 'Atlas case')
    assert_difference -> { user.cases.count } do
      post "/plugins/query_atlas/samples/#{id}/case", params: query
    end
    kase = user.cases.order(:id).last
    assert_equal 'Atlas case', kase.case_name
    assert_equal 12, kase.queries.count
    assert_redirected_to "/case/#{kase.id}"
  end

  # Quepid keeps uploads in its database, and on SQLite the download comes back frozen.
  test 'samples an upload whose download is frozen' do
    download = ActiveStorage::Blob.instance_method(:download)
    ActiveStorage::Blob.define_method(:download) { |&block| download.bind_call(self, &block).freeze }
    get upload_queries
    assert_response :success
    assert_select '#candidates tbody tr', minimum: 1
  ensure
    ActiveStorage::Blob.define_method(:download, download)
  end

  test 'falls back to the file\'s columns when a recipe names others' do
    location = upload_queries.sub('query_col=query', 'query_col=term').sub('freq_col=frequency', 'freq_col=popularity')

    get location
    assert_response :success
    assert_select '.alert-warning', text: /no column "term"; using "query"/
    assert_select '.alert-warning', text: /no column "popularity"; using "frequency"/
    assert_select '.alert-danger', false
    assert_select '#candidates tbody tr', minimum: 1
  end

  test 'explains the strata and offers stratum tabs' do
    get upload_queries
    assert_equal %w[Head Torso Tail], css_select('#tiers .card-title').map(&:text)
    assert_select '[data-controller="query-atlas--candidates"] button[data-query-atlas--candidates-stratum-param]', 4
    assert_select 'a', text: 'Download CSV', count: 0
    frequencies = css_select('#candidates tbody tr td:nth-child(3)').map { |td| td['data-sort'].to_i }
    assert_equal frequencies.sort.reverse, frequencies
  end

  test 'serves the example data, and only that' do
    login_user_for_integration_test user
    get '/plugins/query_atlas'
    assert_select '#exampleDataModal a[href="/plugins/query_atlas/example/queryset-stratified-2000-seed42.csv"]'

    get '/plugins/query_atlas/example/queryset-stratified-2000-seed42.csv'
    assert_response :success
    assert response.body.start_with?('query,frequency,stratum')
    get '/plugins/query_atlas/example/LICENSE-DATA.txt'
    assert_response :success

    get '/plugins/query_atlas/example/..%2Fquepid-query_atlas.gemspec'
    assert_response :not_found
  end

  test 'refuses other files and expired uploads' do
    login_user_for_integration_test user
    post '/plugins/query_atlas/samples', params: { file: Rack::Test::UploadedFile.new(StringIO.new('x'), 'text/plain', original_filename: 'x.txt') }
    assert_redirected_to '/plugins/query_atlas/samples/new'

    get '/plugins/query_atlas/samples/not-a-signed-id'
    assert_redirected_to '/plugins/query_atlas/samples/new'
  end

  private

  def upload_queries
    login_user_for_integration_test user
    post '/plugins/query_atlas/samples', params: { file: csv }
    assert_response :redirect
    response.location
  end
end
