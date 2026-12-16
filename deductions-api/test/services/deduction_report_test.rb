require "test_helper"

class DeductionReportTest < ActiveSupport::TestCase
  setup do
    @report = DeductionReport.new(Warehouse::Local.new)
  end

  test "meta names the source, the world's date and the data's origin" do
    meta = @report.meta
    assert_equal "local", meta[:source]
    assert_equal "2016-05-22", meta[:as_of]
    assert_equal 312, meta[:claims]
    assert_equal money(csv_rows.sum { |row| cents(row, "amount_cents") }), meta[:amount]
    assert_match(/generated/, meta[:data])
  end

  test "summary matches totals worked out without SQL" do
    summary = @report.summary
    assert_equal group_of(csv_rows), summary.slice(:claims, :amount, :recoverable, :disputable_claims)
    assert_equal csv_rows.count { |row| row["verdict"] == "needs_evidence" }, summary[:needs_evidence_claims]
    assert_equal csv_rows.count { |row| row["dispute_deadline"] && days_to_deadline(row) >= 0 }, summary[:window_open_claims]
  end

  test "every breakdown matches a plain Ruby group-by, largest amount first" do
    DeductionReport::BREAKDOWNS.each_key do |by|
      expected = csv_rows.group_by { |row| row[by] }
                         .map { |key, rows| { key: key }.merge(group_of(rows)) }
                         .sort_by { |group| [ -BigDecimal(group[:amount]), group[:key] ] }
      assert_equal expected, @report.breakdown(by)[:groups], "breakdown by #{by}"
    end
  end

  test "aging buckets match day counts on the world's clock and always list every bucket" do
    aging = @report.aging
    [ [ :by_days_open, DeductionReport::AGE_BUCKETS, ->(row) { days_open(row) } ],
      [ :by_days_to_deadline, DeductionReport::DEADLINE_BUCKETS, ->(row) { days_to_deadline(row) } ] ].each do |key, spec, days|
      grouped = csv_rows.select { |row| key == :by_days_open || row["dispute_deadline"] }
                        .group_by { |row| reference_bucket(days.call(row), spec) }
      expected = spec.map { |label, _, _| group_of(grouped.fetch(label, [])).merge(bucket: label) }
      assert_equal expected, aging[key], key.to_s
    end
    assert_equal 312, aging[:by_days_open].sum { |bucket| bucket[:claims] }
  end

  test "days to deadline agree with the main app's own recorded answer for every claim" do
    snapshot = File.expand_path("../../../public-snapshot/snap", __dir__)
    skip "public-snapshot not present" unless Dir.exist?(snapshot)

    csv_rows.each do |row|
      recorded = JSON.parse(File.read(File.join(snapshot, "_api_deductions_#{row['deduction_id']}.json")))
      assert_equal recorded["days_to_deadline"], days_to_deadline(row), "claim #{row['claim_number']}"
    end
  end

  test "repeat offenders are store and code pairs with enough unsupported claims, most recoverable first" do
    [ 1, 2, 3, 5 ].each do |min|
      expected = csv_rows.select { |row| disputable?(row) && cents(row, "recoverable_cents").positive? }
                         .group_by { |row| [ row["store"], row["code"] ] }
                         .select { |_, rows| rows.size >= min }
                         .map do |(store, code), rows|
                           dates = rows.map { |row| row["deduction_date"] }
                           { store: store, code: code }.merge(group_of(rows).except(:disputable_claims))
                                                       .merge(first_claim: dates.min, last_claim: dates.max)
                         end
                         .sort_by { |entry| [ -BigDecimal(entry[:recoverable]), entry[:store], entry[:code] ] }
      assert_equal expected.first(100), @report.repeat_offenders(min_claims: min, limit: 100)[:offenders], "min #{min}"
    end
    assert_equal 2, @report.repeat_offenders(limit: 2)[:offenders].size
  end

  test "caller input never reaches the SQL" do
    assert_raises(DeductionReport::BadRequest) { @report.breakdown("store; DROP TABLE deductions") }
    [ "abc", "0", "1001", "3 OR 1=1", "-1", nil, "2.5" ].each do |bad|
      assert_raises(DeductionReport::BadRequest, bad.inspect) { @report.repeat_offenders(min_claims: bad) }
    end
    assert_raises(DeductionReport::BadRequest) { @report.repeat_offenders(limit: 101) }
    assert_equal 312, Deduction.count
  end

  test "the Snowflake dialect gives the same answers once its two functions are translated" do
    client = SnowflakeShapedClient.new
    snowflake = DeductionReport.new(Warehouse::Snowflake.new(nil, client: client))
    assert_equal @report.meta.except(:source), snowflake.meta.except(:source)
    assert_equal "snowflake", snowflake.meta[:source]
    assert_equal @report.summary, snowflake.summary
    assert_equal @report.aging, snowflake.aging
    DeductionReport::BREAKDOWNS.each_key { |by| assert_equal @report.breakdown(by), snowflake.breakdown(by) }
    assert_equal @report.repeat_offenders(min_claims: 2), snowflake.repeat_offenders(min_claims: 2)
    assert client.statements.any? { |sql| sql.include?("DATEDIFF('day'") }
    assert client.statements.none? { |sql| sql.include?("julianday") }
  end
end
