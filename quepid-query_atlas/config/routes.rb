# frozen_string_literal: true

QueryAtlas::Engine.routes.draw do
  root 'samples#new'
  get 'example/:file', to: 'samples#example', as: :example, constraints: { file: %r{[^/]+} }, format: false
  resources :samples, only: [ :new, :create, :show ]
  post 'samples/:id/case', to: 'samples#create_case', as: :sample_case
end
