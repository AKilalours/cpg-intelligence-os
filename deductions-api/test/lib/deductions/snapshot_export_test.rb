require "test_helper"

class SnapshotExportTest < ActiveSupport::TestCase
  SNAPSHOT = File.expand_path("../../../../public-snapshot/snap", __dir__)

  def write_claim(dir, id, overrides = {})
    record = {
      "deduction_id" => id, "claim_number" => "R-#{id}", "partner" => "KeHE", "store" => "CA_1", "code" => "IA",
      "code_family" => "adjustment", "raw_reason" => "SHORTAGE", "amount" => "12.48", "deduction_date" => "2016-01-01",
      "dispute_deadline" => "2016-06-29", "days_to_deadline" => 38, "status" => "open", "verdict" => "valid",
      "rule" => "shortage_matches_receipt", "supported_amount" => "12.48", "recoverable_amount" => "0.00",
      "engine_version" => "deductions-2.2.0"
    }.merge(overrides)
    File.write(File.join(dir, "_api_deductions_#{id}.json"), record.to_json)
  end

  test "data/ is exactly what the recorded snapshot produces" do
    skip "public-snapshot not present" unless Dir.exist?(SNAPSHOT)

    export = Deductions::SnapshotExport.new(SNAPSHOT).run
    data = Rails.root.join("data")
    assert_equal File.read(data.join("deductions.csv")), export.deductions_csv,
                 "data/deductions.csv is stale: run bin/export-snapshot"
    assert_equal File.read(data.join("world_clock.csv")), export.world_clock_csv
  end

  test "amounts become exact cents and missing amounts stay empty" do
    Dir.mktmpdir do |dir|
      write_claim(dir, 1, "amount" => "1234.05", "supported_amount" => nil)
      write_claim(dir, 2)
      File.write(File.join(dir, "_api_deductions_order_priority_limit_1000.json"), "[]")
      export = Deductions::SnapshotExport.new(dir).run
      assert_equal [ 123_405, 1248 ], export.rows.map { |row| row["amount_cents"] }
      assert_nil export.rows.first["supported_cents"]
      assert_equal "2016-05-22", export.as_of.iso8601
      assert_includes export.deductions_csv.lines[1], ",,0,"
    end
  end

  test "writes into a data folder that does not exist yet" do
    Dir.mktmpdir do |dir|
      write_claim(dir, 1)
      out = File.join(dir, "fresh", "data")
      Deductions::SnapshotExport.new(dir).run.write(out)
      assert File.exist?(File.join(out, "deductions.csv"))
      assert File.exist?(File.join(out, "world_clock.csv"))
    end
  end

  test "refuses fractions of a cent instead of rounding them" do
    Dir.mktmpdir do |dir|
      write_claim(dir, 1, "amount" => "12.485")
      assert_raises(Deductions::SnapshotExport::Error) { Deductions::SnapshotExport.new(dir).run }
    end
  end

  test "refuses claims that disagree on the world's date" do
    Dir.mktmpdir do |dir|
      write_claim(dir, 1)
      write_claim(dir, 2, "days_to_deadline" => 37)
      error = assert_raises(Deductions::SnapshotExport::Error) { Deductions::SnapshotExport.new(dir).run }
      assert_match(/disagree/, error.message)
    end
  end

  test "refuses a repeated claim number" do
    Dir.mktmpdir do |dir|
      write_claim(dir, 1)
      write_claim(dir, 2, "claim_number" => "R-1")
      assert_raises(Deductions::SnapshotExport::Error) { Deductions::SnapshotExport.new(dir).run }
    end
  end
end
