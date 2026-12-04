# frozen_string_literal: true

Gem::Specification.new do |s|
  s.name     = 'quepid-query_atlas'
  s.version  = '0.1.0'
  s.summary  = 'QueryAtlas for Quepid: build head / torso / tail query sets and create cases from them'
  s.authors  = [ 'QueryAtlas contributors' ]
  s.license  = 'MIT'
  s.homepage = 'https://github.com/frutik/QueryAtlas'
  s.files    = Dir['lib/**/*', 'app/**/*', 'config/**/*', 'README.md']
  s.required_ruby_version = '>= 4.0'
  s.metadata['rubygems_mfa_required'] = 'true'
end
