require "csv"

module SnowflakeSqlApi
  # Loads data/deductions.csv and data/world_clock.csv into Snowflake, all or nothing:
  # rows go into DEDUCTIONS_LOAD, the totals are checked there, and only then is it swapped
  # with DEDUCTIONS in one step. A failed load leaves yesterday's table in place.
  class Loader
    BATCH = 25
    TABLE_DDL = <<~SQL.freeze
      (
        deduction_id      NUMBER(12,0) NOT NULL PRIMARY KEY,
        claim_number      VARCHAR NOT NULL,
        partner           VARCHAR NOT NULL,
        store             VARCHAR NOT NULL,
        code              VARCHAR NOT NULL,
        code_family       VARCHAR NOT NULL,
        raw_reason        VARCHAR,
        amount_cents      NUMBER(14,0) NOT NULL,
        deduction_date    DATE NOT NULL,
        dispute_deadline  DATE,
        status            VARCHAR NOT NULL,
        verdict           VARCHAR NOT NULL,
        rule              VARCHAR NOT NULL,
        supported_cents   NUMBER(14,0),
        recoverable_cents NUMBER(14,0) NOT NULL,
        engine_version    VARCHAR NOT NULL
      )
    SQL

    def initialize(client, data_dir:, out: $stdout)
      @client = client
      @data_dir = data_dir
      @out = out
    end

    def run
      rows = CSV.read(File.join(@data_dir, "deductions.csv"), headers: true).map(&:to_h)
      as_of = CSV.read(File.join(@data_dir, "world_clock.csv"), headers: true).first.fetch("as_of_date")
      expected = totals(rows)

      @client.query("CREATE TABLE IF NOT EXISTS deductions #{TABLE_DDL}")
      @client.query("CREATE OR REPLACE TABLE deductions_load #{TABLE_DDL}")
      rows.each_slice(BATCH) { |batch| insert(batch) }
      check!("deductions_load", expected)
      @client.query("ALTER TABLE deductions_load SWAP WITH deductions")
      @client.query("DROP TABLE IF EXISTS deductions_load")

      @client.query("CREATE OR REPLACE TABLE world_clock (as_of_date DATE NOT NULL)")
      @client.query("INSERT INTO world_clock (as_of_date) SELECT TO_DATE(column1, 'YYYY-MM-DD') FROM VALUES (?)",
                    bindings: [ as_of ])

      check!("deductions", expected)
      @out.puts "Snowflake: #{expected[:claims]} claims, #{format('%.2f', expected[:amount_cents] / 100.0)} total, as of #{as_of}"
      expected
    end

    private

    def insert(batch)
      columns = Deductions::Columns::ALL
      placeholders = Array.new(batch.size) { "(#{Array.new(columns.size, '?').join(', ')})" }.join(",\n")
      casts = columns.each_with_index.map { |column, index| cast("column#{index + 1}", column) }
      sql = <<~SQL
        INSERT INTO deductions_load (#{columns.join(', ')})
        SELECT #{casts.join(', ')}
        FROM VALUES #{placeholders}
      SQL
      @client.query(sql, bindings: batch.flat_map { |row| columns.map { |column| row[column].to_s } })
    end

    # Every value travels as text; the SQL turns it back into its real type. Empty text is NULL.
    def cast(ref, column)
      value = Deductions::Columns::NULLABLE.include?(column) ? "NULLIF(#{ref}, '')" : ref
      if Deductions::Columns::INTEGER.include?(column)
        "TO_NUMBER(#{value})"
      elsif Deductions::Columns::DATE.include?(column)
        "TO_DATE(#{value}, 'YYYY-MM-DD')"
      else
        value
      end
    end

    def totals(rows)
      {
        claims: rows.size,
        amount_cents: rows.sum { |row| Integer(row.fetch("amount_cents"), 10) },
        recoverable_cents: rows.sum { |row| Integer(row.fetch("recoverable_cents"), 10) }
      }
    end

    def check!(table, expected)
      row = @client.query(<<~SQL).first
        SELECT COUNT(*) AS claims, SUM(amount_cents) AS amount_total_cents, SUM(recoverable_cents) AS recoverable_total_cents
        FROM #{table}
      SQL
      found = { claims: "claims", amount_cents: "amount_total_cents", recoverable_cents: "recoverable_total_cents" }
              .transform_values { |name| Integer(row.fetch(name).to_s, 10) }
      return if found == expected

      raise QueryError, "#{table} holds #{found}, expected #{expected}; DEDUCTIONS was not replaced"
    end
  end
end
