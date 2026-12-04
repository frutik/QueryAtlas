# frozen_string_literal: true

module QueryAtlas
  # QueryAtlas as a Quepid page plugin: build a head / torso / tail query set from a query log
  # and turn it into a case. See README.md and Quepid's docs/plugins.md.
  class Engine < ::Rails::Engine
    isolate_namespace QueryAtlas

    # The settings panel's Stimulus controller, served through Quepid's importmap.
    initializer 'query_atlas.importmap', before: 'importmap' do |app|
      app.config.importmap.paths << root.join('config/importmap.rb')
      app.config.importmap.cache_sweepers << root.join('app/javascript')
      app.config.assets.paths << root.join('app/javascript')
    end

    initializer 'query_atlas.register' do
      Quepid::Plugins.register(
        name:        'query_atlas',
        types:       [ :page ],
        label:       'Query Atlas',
        icon:        'bi-globe2',
        description: 'Build a representative query set (head / torso / tail) from a query log and create a case from it.',
        vendor:      'QueryAtlas',
        repository:  'https://github.com/frutik/QueryAtlas',
        engine:      self,
        quepid_api:  1
      )
    end
  end
end
