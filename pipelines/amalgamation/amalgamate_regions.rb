# frozen_string_literal: true

# Combines municipal ETLocal datasets into regions (RES regions, provinces or any other set of
# municipalities) and writes the result as ONE data migration in ETLocal, with a subdirectory per
# region. Every region keeps its own commit message listing the areas it was combined from.
#
# The actual combining is done by ETLocal's own Amalgamator::Combiner, so the combination method
# of every key (sum, weighted average, flexible shares, ...) is exactly the same as for
# `rails dataset:combine`. This script only replaces the "one migration per region" export.
#
# Run from the ETLocal directory, against a database that contains the municipal data you want
# to combine (normally a fresh production dump with the municipal migrations applied):
#
#   bin/rails runner ../etdataset/pipelines/amalgamation/amalgamate_regions.rb \
#     mapping=../etdataset/pipelines/amalgamation/mappings/res_regions_2023.csv \
#     slug=update_road_fuel_demand_regions \
#     year=2023
#
# Arguments (key=value):
#   mapping   Path(s) to mapping CSVs, comma separated. Columns:
#             source_geo_id,target_geo_id,target_name,target_parent
#   slug      Name of the migration, e.g. 'update_road_fuel_demand_regions'
#   year      Every source dataset must have at least this analysis_year, e.g. 2023
#   message   (optional) Extra paragraph added to every commit message, e.g. why the regions were
#             updated
#   only      (optional) Comma separated target geo-ids to restrict the run to
#   dry_run   (optional) 'true' to only print the plan and the diff report, without writing a
#             migration
#
# For an existing region, data.csv only contains the keys whose value changes; a new region gets
# every key. Besides the migration, a diff report is written to tmp/amalgamation_<slug>_diff.csv
# with every value that the migration will change in an existing region.

require 'csv'
require 'amalgamator/combiner'

module AmalgamateRegions
  MAPPING_HEADERS = %w[source_geo_id target_geo_id target_name target_parent].freeze

  Target = Struct.new(:geo_id, :name, :parent, :source_geo_ids, :dataset, keyword_init: true) do
    def directory_name
      "#{geo_id}_#{name}".gsub(/[^\w]/, '_').squeeze('_').downcase
    end
  end

  module_function

  def abort!(message)
    warn("\nERROR: #{message}\nNothing was written.")
    exit(1)
  end

  def parse_arguments(argv)
    args = argv.to_h do |arg|
      key, value = arg.split('=', 2)
      abort!("Arguments should look like key=value, got '#{arg}'") if value.nil?
      [key.strip, value.strip]
    end

    unknown = args.keys - %w[mapping slug year message only dry_run]
    abort!("Unknown argument(s): #{unknown.join(', ')}") if unknown.any?

    missing = %w[mapping slug year].reject { |key| args[key].present? }
    abort!("Missing argument(s): #{missing.join(', ')}") if missing.any?

    unless args['slug'].match?(/\A[a-z0-9_]+\z/)
      abort!("slug should only contain lowercase letters, digits and underscores, got '#{args['slug']}'")
    end

    args.merge(
      'mapping' => args['mapping'].split(',').map(&:strip),
      'only' => args['only'].to_s.split(',').map(&:strip).compact_blank,
      'dry_run' => args['dry_run'] == 'true'
    )
  end

  # Reads the mapping CSVs and groups their rows into targets. Every target must have one name
  # and one parent, and a municipality may appear only once per target.
  def read_targets(paths, only)
    rows = paths.flat_map do |path|
      abort!("Mapping file not found: #{path}") unless File.exist?(path)

      table = CSV.read(path, headers: true, encoding: 'bom|utf-8')

      if table.headers != MAPPING_HEADERS
        abort!("#{path} should have the columns #{MAPPING_HEADERS.join(',')}, got #{table.headers.join(',')}")
      end

      table.each_with_index.map do |row, index|
        values = row.to_h.transform_values { |v| v.to_s.strip }
        blank = values.select { |_k, v| v.empty? }.keys
        abort!("#{path} line #{index + 2}: empty #{blank.join(', ')}") if blank.any?

        values
      end
    end

    targets = rows.group_by { |row| row['target_geo_id'] }.map do |geo_id, target_rows|
      names = target_rows.map { |r| r['target_name'] }.uniq
      parents = target_rows.map { |r| r['target_parent'] }.uniq
      sources = target_rows.map { |r| r['source_geo_id'] }

      abort!("#{geo_id} has more than one target_name: #{names.join(', ')}") if names.length > 1
      abort!("#{geo_id} has more than one target_parent: #{parents.join(', ')}") if parents.length > 1

      duplicates = sources.tally.select { |_id, count| count > 1 }.keys
      abort!("#{geo_id} lists these sources more than once: #{duplicates.join(', ')}") if duplicates.any?

      Target.new(geo_id: geo_id, name: names.first, parent: parents.first, source_geo_ids: sources.sort)
    end

    if only.any?
      unknown = only - targets.map(&:geo_id)
      abort!("only= mentions targets that are not in the mapping: #{unknown.join(', ')}") if unknown.any?

      targets.select! { |target| only.include?(target.geo_id) }
    end

    targets.sort_by(&:geo_id)
  end

  # Checks the source datasets before combining anything: a source without a dataset would
  # silently drop out of the sum, and an outdated one would mix data years.
  def validate_sources(targets, year)
    source_geo_ids = targets.flat_map(&:source_geo_ids).uniq
    datasets = Dataset.where(geo_id: source_geo_ids, user: User.robot).index_by(&:geo_id)

    missing = source_geo_ids - datasets.keys
    abort!("No dataset found for these sources: #{missing.sort.join(', ')}") if missing.any?

    outdated = datasets.values.select do |dataset|
      dataset.editable_attributes.find('analysis_year').value.to_i < year.to_i
    end

    if outdated.any?
      abort!("These sources have an analysis_year before #{year}: #{outdated.map(&:geo_id).sort.join(', ')}")
    end
  end

  # Existing targets keep their current name and parent, so an amalgamation never renames a
  # dataset by accident. A different spelling in the mapping only gives a warning.
  def attach_existing_datasets(targets)
    targets.each do |target|
      target.dataset = Dataset.find_by(geo_id: target.geo_id, user: User.robot)
      next unless target.dataset

      { name: target.name, parent: target.parent }.each do |attribute, mapped|
        current = target.dataset.public_send(attribute)
        next if current == mapped

        puts "  NOTE #{target.geo_id}: keeping existing #{attribute} '#{current}' (mapping says '#{mapped}')"
        target[attribute] = current
      end
    end
  end

  def combine(target, year, slug)
    Amalgamator::Combiner.new(
      target_dataset_geo_id: target.geo_id,
      source_data_year: year,
      source_dataset_geo_ids: target.source_geo_ids,
      target_area_name: target.name,
      target_parent_name: target.parent,
      migration_slug: slug
    ).result
  end

  def data_csv(target, values)
    CSV.generate do |csv|
      csv << (%w[geo_id name parent] + values.keys.map(&:to_s))
      csv << ([target.geo_id, target.name, target.parent] + values.values)
    end
  end

  def commits_yml(target, message)
    source_names = Dataset.where(geo_id: target.source_geo_ids, user: User.robot).order(:name).pluck(:name)
    text = "Sum of the following areas: #{source_names.join(', ')}"
    text += "\n\n#{message}" if message.present?

    [{ 'fields' => [:all], 'message' => text }].to_yaml
  end

  # Lists the values the importer will actually change, using the same rule as CSVImporter: a value
  # is skipped when it equals the latest edit. Reads the CSV back so values are compared after the
  # same round trip as during the migration.
  def diff(target, csv_content)
    return [] unless target.dataset

    row = CSV.parse(csv_content, headers: true, converters: :numeric).first
    attributes = target.dataset.editable_attributes

    (row.headers - %w[geo_id name parent]).filter_map do |key|
      value = DatasetEdit.cast_from_csv(key, row[key])
      next if value.nil?

      attribute = attributes.find(key)
      next if attribute&.latest && attribute.latest.cast_value == value

      [target.geo_id, key, attribute&.value, value]
    end
  end

  def print_diff_summary(changes, targets)
    existing = targets.count(&:dataset)
    puts "\nValues that will change in the #{existing} existing region(s):"

    if changes.empty?
      puts '  none'
      return
    end

    changes.group_by { |change| change[1] }.sort_by { |key, rows| [-rows.length, key] }.each do |key, rows|
      max_relative = rows.map { |_g, _k, old, new| relative_change(old, new) }.compact.max
      relative = max_relative ? format(', max %.2g%%', max_relative * 100) : ''
      puts format('  %-75s %3d region(s)%s', key, rows.length, relative)
    end
  end

  def relative_change(old, new)
    return nil unless old.is_a?(Numeric) && new.is_a?(Numeric) && !old.zero?

    ((new - old) / old).abs
  end

  def write_migration(slug, contents)
    migrate_directory = Rails.root.join('db/migrate')

    if migrate_directory.glob("*_#{slug}.rb").any?
      abort!("A migration named '#{slug}' already exists in db/migrate. Choose another slug.")
    end

    version = Time.now.utc.strftime('%Y%m%d%H%M%S')
    name = "#{version}_#{slug}"
    data_directory = migrate_directory.join(name)

    contents.each do |directory_name, files|
      directory = data_directory.join(directory_name)
      directory.mkpath
      files.each { |filename, content| directory.join(filename).write(content) }
    end

    migrate_directory.join("#{name}.rb").write(migration_source(name, slug.camelize))

    migrate_directory.join("#{name}.rb")
  end

  # A data migration like the ones ETLocal generates, but running CSVImporter once per
  # subdirectory. Everything happens in one transaction: if one region fails, none is updated.
  def migration_source(name, class_name)
    <<~RUBY
      # Generated by etdataset/pipelines/amalgamation/amalgamate_regions.rb
      class #{class_name} < ActiveRecord::Migration[5.0]
        def self.up
          directory = Rails.root.join('db/migrate/#{name}')
          datasets  = []

          ActiveRecord::Base.transaction do
            directory.children.select(&:directory?).sort.each do |region_directory|
              CSVImporter.run(
                region_directory.join('data.csv'),
                region_directory.join('commits.yml'),
                create_missing_datasets: true
              ) do |row, runner|
                print "Updating \#{row['geo_id']}... "

                commits = runner.call
                dataset = Dataset.find_by(geo_id: row['geo_id'], user: User.robot)

                if commits.any?
                  datasets.push(dataset)
                  puts 'done!'
                else
                  puts 'nothing to change!'
                end
              end
            end
          end

          puts
          puts "Updated \#{datasets.length} datasets with the following IDs:"
          puts "  \#{datasets.map(&:id).join(',')}"
        rescue ActiveRecord::RecordInvalid => e
          if e.record.is_a?(Commit) && e.record.errors['dataset_edits.value'].any?
            warn('')
            warn('-' * 80)
            warn('The following errors occurred while processing CSV rows:')
            warn('')

            e.record.dataset_edits.reject(&:valid?).each do |edit|
              edit.errors.each do |error|
                warn("* \#{edit.commit.dataset.geo_id}: \#{edit.key}: \#{error.attribute} \#{error.message}")
              end
            end

            warn('-' * 80)
          end

          raise e
        end

        def self.down
          raise ActiveRecord::IrreversibleMigration
        end
      end
    RUBY
  end

  def run(argv)
    args = parse_arguments(argv)
    targets = read_targets(args['mapping'], args['only'])

    puts "Combining #{targets.length} region(s) from #{targets.sum { |t| t.source_geo_ids.length }} source rows"

    validate_sources(targets, args['year'])
    attach_existing_datasets(targets)

    contents = {}
    changes = []

    targets.each do |target|
      status = target.dataset ? 'update' : 'NEW'
      puts format('  %-8s %-6s %-35s %3d sources', target.geo_id, status, target.name, target.source_geo_ids.length)

      values = combine(target, args['year'], args['slug'])
      target_changes = diff(target, data_csv(target, values))
      changes.concat(target_changes)

      # Existing regions only get the keys that change, so the migration cannot overwrite values
      # that were edited in production after the dump was taken, and is easy to review. New
      # regions need every key.
      if target.dataset
        if target_changes.empty?
          puts "           nothing changes, #{target.geo_id} is left out of the migration"
          next
        end

        changed_keys = target_changes.map { |change| change[1] }
        values = values.select { |key, _value| changed_keys.include?(key.to_s) }
      end

      csv_content = data_csv(target, values)

      contents[target.directory_name] = {
        'data.csv' => csv_content,
        'commits.yml' => commits_yml(target, args['message'])
      }
    end

    print_diff_summary(changes, targets)

    report_path = Rails.root.join("tmp/amalgamation_#{args['slug']}_diff.csv")
    CSV.open(report_path, 'w') do |csv|
      csv << %w[geo_id key current new]
      changes.each { |change| csv << change }
    end
    puts "\nDiff report: #{report_path}"

    if args['dry_run']
      puts "\nDry run: no migration written."
      return
    end

    if contents.empty?
      puts "\nNothing changes in any region: no migration written."
      return
    end

    migration_path = write_migration(args['slug'], contents)
    puts "\nMigration written: #{migration_path.relative_path_from(Rails.root)}"
    puts 'Run it with: bin/rails db:migrate'
  end
end

AmalgamateRegions.run(ARGV)
