namespace :deductions do
  desc "Load data/*.csv into the local SQLite database"
  task load_local: :environment do
    count = Deductions::LocalLoad.run
    puts "Local warehouse: #{count} claims loaded"
  end
end

namespace :snowflake do
  loader_config = lambda do
    SnowflakeSqlApi::Config.from_env(role_env: "SNOWFLAKE_LOADER_ROLE", default_role: "CPG_LOADER")
  end
  reader_config = lambda do
    SnowflakeSqlApi::Config.from_env(role_env: "SNOWFLAKE_ROLE", default_role: "CPG_READER")
  end
  # One clear line instead of a stack trace when Snowflake says no.
  plain_errors = lambda do |&block|
    block.call
  rescue SnowflakeSqlApi::Error, Warehouse::Error => error
    abort "Snowflake: #{error.message}"
  end

  desc "Print the one-time Snowflake setup SQL with this machine's public key in it"
  task setup_sql: :environment do
    config = SnowflakeSqlApi::Config.from_env({ "SNOWFLAKE_ACCOUNT" => "unused" }.merge(ENV),
                                               role_env: "SNOWFLAKE_ROLE", default_role: "CPG_READER")
    key = SnowflakeSqlApi::KeyPair.new(config)
    template = File.read(Rails.root.join("snowflake", "setup.sql"))
    puts template.gsub("<PUBLIC_KEY>", key.public_key_body)
  end

  desc "Check that Snowflake accepts this machine's key for both roles"
  task ping: :environment do
    plain_errors.call do
      [ loader_config.call, reader_config.call ].each do |config|
        row = SnowflakeSqlApi::Client.new(config)
                                 .query("SELECT CURRENT_ROLE() AS signed_in_role, CURRENT_WAREHOUSE() AS warehouse_name").first
        puts "Signed in to #{config.account} as #{config.user} with role #{row['signed_in_role']} on #{row['warehouse_name']}"
      end
    end
  end

  desc "Load data/*.csv into Snowflake (all or nothing)"
  task load: :environment do
    plain_errors.call do
      client = SnowflakeSqlApi::Client.new(loader_config.call)
      SnowflakeSqlApi::Loader.new(client, data_dir: Rails.root.join("data")).run
    end
  end

  desc "Ask every report of both warehouses and fail unless the answers are identical"
  task parity: :environment do
    $stdout.sync = true
    Deductions::LocalLoad.run
    local = DeductionReport.new(Warehouse::Local.new)
    snowflake = DeductionReport.new(Warehouse::Snowflake.new(reader_config.call))
    checks = {
      "meta" => ->(report) { report.meta.except(:source) },
      "summary" => ->(report) { report.summary },
      "aging" => ->(report) { report.aging }
    }
    DeductionReport::BREAKDOWNS.each_key { |by| checks["breakdown #{by}"] = ->(report) { report.breakdown(by) } }
    [ 1, 2, 3, 5 ].each do |min|
      checks["repeat_offenders min_claims=#{min}"] = ->(report) { report.repeat_offenders(min_claims: min, limit: 100) }
    end

    # Every check runs even when one fails, so a single run lists every problem.
    failed = checks.reject do |name, ask|
      same = ask.call(local) == ask.call(snowflake)
      puts "#{same ? 'same' : 'DIFFERENT'}  #{name}"
      same
    rescue SnowflakeSqlApi::Error, Warehouse::Error => error
      puts "ERROR  #{name}: #{error.message.squish}"
      false
    end
    abort "Snowflake and local disagree on: #{failed.keys.join(', ')}" if failed.any?
    puts "All #{checks.size} answers identical in Snowflake and local"
  end
end
