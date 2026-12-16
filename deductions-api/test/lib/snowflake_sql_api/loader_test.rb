require "test_helper"

class SnowflakeLoaderTest < ActiveSupport::TestCase
  # Records every statement and answers the two totals checks.
  class RecordingClient
    attr_reader :calls

    def initialize(totals)
      @totals = totals
      @calls = []
    end

    def query(sql, bindings: [])
      @calls << [ sql.squish, bindings ]
      sql.include?("SUM(amount_cents)") ? [ @totals ] : []
    end
  end

  def csv_totals
    { "claims" => csv_rows.size.to_s,
      "amount_total_cents" => csv_rows.sum { |row| cents(row, "amount_cents") }.to_s,
      "recoverable_total_cents" => csv_rows.sum { |row| cents(row, "recoverable_cents") }.to_s }
  end

  def load_with(client)
    SnowflakeSqlApi::Loader.new(client, data_dir: Rails.root.join("data"), out: StringIO.new).run
  end

  test "loads into a side table, checks it, then swaps it in" do
    client = RecordingClient.new(csv_totals)
    load_with(client)
    statements = client.calls.map(&:first)
    order = [ "CREATE TABLE IF NOT EXISTS deductions", "CREATE OR REPLACE TABLE deductions_load",
              "INSERT INTO deductions_load", "FROM deductions_load", "ALTER TABLE deductions_load SWAP WITH deductions",
              "DROP TABLE IF EXISTS deductions_load", "CREATE OR REPLACE TABLE world_clock", "INSERT INTO world_clock" ]
    positions = order.map { |part| statements.index { |sql| sql.include?(part) } }
    assert positions.all?, "missing a step: #{order.zip(positions).select { |_, at| at.nil? }.map(&:first)}"
    assert_equal positions.sort, positions
  end

  test "sends every row once, as text, in batches with matching placeholders" do
    client = RecordingClient.new(csv_totals)
    load_with(client)
    inserts = client.calls.select { |sql, _| sql.start_with?("INSERT INTO deductions_load") }
    assert_equal (312 / 25.0).ceil, inserts.size
    inserts.each { |sql, bindings| assert_equal sql.count("?"), bindings.size }
    sent = inserts.flat_map(&:last).each_slice(Deductions::Columns::ALL.size).to_a
    assert_equal csv_rows.map { |row| Deductions::Columns::ALL.map { |column| row[column].to_s } }, sent
    assert sent.flatten.all?(String)
    assert_includes inserts.first.first, "TO_NUMBER(NULLIF(column14, ''))"
    assert_includes inserts.first.first, "TO_DATE(column9, 'YYYY-MM-DD')"
  end

  test "does not swap when the side table's totals are wrong" do
    client = RecordingClient.new(csv_totals.merge("amount_total_cents" => "1"))
    assert_raises(SnowflakeSqlApi::QueryError) { load_with(client) }
    refute client.calls.any? { |sql, _| sql.include?("SWAP") }
  end
end
