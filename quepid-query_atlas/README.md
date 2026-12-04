# quepid-query_atlas

[QueryAtlas](https://github.com/frutik/QueryAtlas) as a Quepid page plugin: upload a query log
(CSV/TSV, a query column and optionally a frequency column), split it into head / torso / tail by
share of traffic, draw a seeded sample (stratified, PPS, uniform or top N), then create a Quepid
case with the sampled queries. A recipe saved from the QueryAtlas app can be uploaded with the
log to restore its settings.

`lib/query_atlas/population.rb` is a port of QueryAtlas's `app/core.py` without DuckDB. For the same
file and recipe it gives the same CSV as the Python app (`test/population_test.rb` checks this
against output of the Python app in `test/fixtures/`). It holds the population in memory, so it is
for uploads up to 50 MB, not the 40M-query Parquet populations the Python app handles.

Uploads are kept as Active Storage blobs for a day; the plugin has no tables.

The **Sample data** popup on the upload page serves the files in this repository's
[`example/`](../example) folder, so the plugin must be installed from a QueryAtlas checkout (git or
path), not as a gem packaged on its own.

## Install

Add it to Quepid's `Gemfile.plugins` (see Quepid's `docs/plugins.md`) and restart Quepid:

```ruby
gem 'quepid-query_atlas', git: 'https://github.com/frutik/QueryAtlas', glob: 'quepid-query_atlas/*.gemspec', tag: 'v0.1.0'
```

## Develop against a local Quepid

With QueryAtlas checked out next to Quepid (`../QueryAtlas`), Quepid's Docker container needs to
see it. Add a `docker-compose.override.yml` (git-ignored) to Quepid:

```yaml
services:
  app:
    volumes:
      - ../QueryAtlas:/srv/QueryAtlas
```

then point `Gemfile.plugins` at it and recreate the container:

```ruby
gem 'quepid-query_atlas', path: '../QueryAtlas/quepid-query_atlas'
```

```sh
docker compose exec app env BUNDLE_GEMFILE=/srv/app/Gemfile.plugins bundle install
docker compose up -d --no-deps app
```

Tests run inside Quepid: `docker compose exec app bin/rails test ../QueryAtlas/quepid-query_atlas/test`.
