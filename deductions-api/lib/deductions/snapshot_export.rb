require "fileutils"
require "bigdecimal"
require "csv"
require "date"
require "json"

module Deductions
  # Turns the deduction answers recorded in ../public-snapshot (the main app's own API output,
  # one JSON file per claim) into data/deductions.csv and data/world_clock.csv.
  #
  # The claims are generated on real Walmart (M5) sales and KeHE's published deduction codes;
  # they are not real retailer remittances. The source file says so and so does the README.
  class SnapshotExport
    FILE_PATTERN = /\A_api_deductions_(\d+)\.json\z/
    Error = Class.new(StandardError)

    attr_reader :rows, :as_of

    def initialize(snapshot_dir)
      @snapshot_dir = snapshot_dir
    end

    def run
      files = Dir.children(@snapshot_dir).select { |name| FILE_PATTERN.match?(name) }
      raise Error, "no deduction files in #{@snapshot_dir}" if files.empty?

      records = files.map { |name| JSON.parse(File.read(File.join(@snapshot_dir, name))) }
      @rows = records.map { |record| row_for(record) }.sort_by { |row| row["deduction_id"] }
      @as_of = world_date(records)
      check_unique!
      self
    end

    def write(data_dir)
      FileUtils.mkdir_p(data_dir)
      File.write(File.join(data_dir, "deductions.csv"), deductions_csv)
      File.write(File.join(data_dir, "world_clock.csv"), world_clock_csv)
    end

    def deductions_csv
      CSV.generate(headers: Columns::ALL, write_headers: true) do |csv|
        rows.each { |row| csv << Columns::ALL.map { |column| row[column] } }
      end
    end

    def world_clock_csv
      CSV.generate { |csv| csv << [ "as_of_date" ] << [ as_of.iso8601 ] }
    end

    private

    def row_for(record)
      {
        "deduction_id" => Integer(record.fetch("deduction_id")),
        "claim_number" => record.fetch("claim_number"),
        "partner" => record.fetch("partner"),
        "store" => record.fetch("store"),
        "code" => record.fetch("code"),
        "code_family" => record.fetch("code_family"),
        "raw_reason" => record["raw_reason"],
        "amount_cents" => cents(record.fetch("amount")),
        "deduction_date" => Date.iso8601(record.fetch("deduction_date")).iso8601,
        "dispute_deadline" => record["dispute_deadline"] && Date.iso8601(record["dispute_deadline"]).iso8601,
        "status" => record.fetch("status"),
        "verdict" => record.fetch("verdict"),
        "rule" => record.fetch("rule"),
        "supported_cents" => record["supported_amount"] && cents(record["supported_amount"]),
        "recoverable_cents" => cents(record.fetch("recoverable_amount")),
        "engine_version" => record.fetch("engine_version")
      }
    end

    # "12.48" -> 1248. Refuses anything that is not a whole number of cents instead of rounding it.
    def cents(text)
      value = BigDecimal(text.to_s) * 100
      raise Error, "amount #{text.inspect} is not a whole number of cents" unless value.frac.zero?

      value.to_i
    end

    # The world's "today": every claim's deadline minus its days-to-deadline must agree on one date.
    def world_date(records)
      dates = records.filter_map do |record|
        next unless record["dispute_deadline"] && record["days_to_deadline"]

        Date.iso8601(record["dispute_deadline"]) - Integer(record["days_to_deadline"])
      end.uniq
      raise Error, "claims disagree on the as-of date: #{dates.sort.map(&:iso8601).join(', ')}" unless dates.size == 1

      dates.first
    end

    def check_unique!
      ids = rows.map { |row| row["deduction_id"] }
      raise Error, "duplicate deduction ids" unless ids.uniq.size == ids.size

      claims = rows.map { |row| [ row["partner"], row["claim_number"] ] }
      raise Error, "duplicate claim numbers" unless claims.uniq.size == claims.size
    end
  end
end
