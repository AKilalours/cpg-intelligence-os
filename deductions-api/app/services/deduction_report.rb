# The four questions the API answers, asked of whichever warehouse is plugged in.
#
# The SQL is written once. Each warehouse supplies a dialect with the two things that differ
# between SQLite and Snowflake (date arithmetic and date-to-text), so the same report runs on
# both and test/services/deduction_report_test.rb pins the answers.
#
# Output names never repeat a table column (amount_total_cents, not amount_cents): Snowflake reads
# a repeated name in ORDER BY or HAVING as the output, so SUM(amount_cents) there would become a
# sum of a sum and fail. test/sql_names_test.rb holds every query to that.
#
# No caller text ever reaches the SQL: grouping columns come from a fixed list, and numbers are
# parsed to Integer before they are written into a query.
class DeductionReport
  BadRequest = Class.new(StandardError)

  BREAKDOWNS = {
    "store" => "store",
    "code" => "code",
    "code_family" => "code_family",
    "verdict" => "verdict",
    "rule" => "rule",
    "partner" => "partner"
  }.freeze

  # Days since the claim was taken, measured on the world's clock (the data ends 2016-05-22),
  # not today's date: otherwise every claim would look ten years old.
  AGE_BUCKETS = [
    [ "0-30", 0, 30 ], [ "31-60", 31, 60 ], [ "61-90", 61, 90 ],
    [ "91-180", 91, 180 ], [ "181-365", 181, 365 ], [ "366+", 366, nil ]
  ].freeze

  # Days left to dispute, from the partner's published dispute window.
  DEADLINE_BUCKETS = [
    [ "past_deadline", nil, -1 ], [ "0-14", 0, 14 ], [ "15-30", 15, 30 ], [ "31+", 31, nil ]
  ].freeze

  # Claims the rules engine found at least partly unsupported.
  DISPUTABLE = "verdict IN ('invalid', 'partially_valid')".freeze

  def initialize(warehouse)
    @warehouse = warehouse
    @dialect = warehouse.dialect
  end

  def meta
    row = one(<<~SQL)
      SELECT COUNT(*) AS claims,
             SUM(amount_cents) AS amount_total_cents,
             #{@dialect.date_text('MIN(deduction_date)')} AS first_claim,
             #{@dialect.date_text('MAX(deduction_date)')} AS last_claim,
             (SELECT #{@dialect.date_text('MAX(as_of_date)')} FROM world_clock) AS as_of
      FROM deductions
    SQL
    {
      source: @warehouse.name,
      as_of: row["as_of"],
      claims: int(row["claims"]),
      amount: money(row["amount_total_cents"]),
      claims_from: row["first_claim"],
      claims_to: row["last_claim"],
      data: "Deduction claims generated on real Walmart (M5) store sales with KeHE's published deduction codes"
    }
  end

  def summary
    totals = one(<<~SQL)
      SELECT COUNT(*) AS claims,
             SUM(amount_cents) AS amount_total_cents,
             SUM(recoverable_cents) AS recoverable_total_cents,
             SUM(CASE WHEN #{DISPUTABLE} THEN 1 ELSE 0 END) AS disputable_claims,
             SUM(CASE WHEN verdict = 'needs_evidence' THEN 1 ELSE 0 END) AS needs_evidence_claims,
             SUM(CASE WHEN dispute_deadline >= w.as_of THEN 1 ELSE 0 END) AS window_open_claims
      FROM deductions
      CROSS JOIN (SELECT MAX(as_of_date) AS as_of FROM world_clock) w
    SQL
    {
      claims: int(totals["claims"]),
      amount: money(totals["amount_total_cents"]),
      recoverable: money(totals["recoverable_total_cents"]),
      disputable_claims: int(totals["disputable_claims"]),
      needs_evidence_claims: int(totals["needs_evidence_claims"]),
      window_open_claims: int(totals["window_open_claims"]),
      by_verdict: breakdown("verdict")[:groups]
    }
  end

  def aging
    {
      as_of: meta[:as_of],
      by_days_open: buckets(@dialect.days_between("deduction_date", "w.as_of"), AGE_BUCKETS),
      by_days_to_deadline: buckets(@dialect.days_between("w.as_of", "dispute_deadline"), DEADLINE_BUCKETS,
                                   where: "dispute_deadline IS NOT NULL")
    }
  end

  def breakdown(by)
    column = BREAKDOWNS.fetch(by.to_s) { raise BadRequest, "by must be one of: #{BREAKDOWNS.keys.join(', ')}" }
    rows = @warehouse.select(<<~SQL)
      SELECT #{column} AS group_key,
             COUNT(*) AS claims,
             SUM(amount_cents) AS amount_total_cents,
             SUM(recoverable_cents) AS recoverable_total_cents,
             SUM(CASE WHEN #{DISPUTABLE} THEN 1 ELSE 0 END) AS disputable_claims
      FROM deductions
      GROUP BY #{column}
      ORDER BY amount_total_cents DESC, group_key
    SQL
    { by: by.to_s, groups: rows.map { |row| group(row, "group_key") } }
  end

  # Store and deduction code pairs that keep taking claims the engine found unsupported.
  def repeat_offenders(min_claims: 3, limit: 10)
    min_claims = bounded(min_claims, "min_claims", 1, 1000)
    limit = bounded(limit, "limit", 1, 100)
    rows = @warehouse.select(<<~SQL)
      SELECT store, code,
             COUNT(*) AS claims,
             SUM(amount_cents) AS amount_total_cents,
             SUM(recoverable_cents) AS recoverable_total_cents,
             #{@dialect.date_text('MIN(deduction_date)')} AS first_claim,
             #{@dialect.date_text('MAX(deduction_date)')} AS last_claim
      FROM deductions
      WHERE #{DISPUTABLE} AND recoverable_cents > 0
      GROUP BY store, code
      HAVING COUNT(*) >= #{min_claims}
      ORDER BY recoverable_total_cents DESC, store, code
      LIMIT #{limit}
    SQL
    {
      min_claims: min_claims,
      offenders: rows.map do |row|
        {
          store: row["store"], code: row["code"], claims: int(row["claims"]),
          amount: money(row["amount_total_cents"]), recoverable: money(row["recoverable_total_cents"]),
          first_claim: row["first_claim"], last_claim: row["last_claim"]
        }
      end
    }
  end

  private

  def buckets(days_expr, spec, where: "1 = 1")
    cases = spec.each_with_index.map do |(_, low, high), index|
      bounds = [ low && "#{days_expr} >= #{low}", high && "#{days_expr} <= #{high}" ].compact.join(" AND ")
      "WHEN #{bounds} THEN #{index}"
    end
    rows = @warehouse.select(<<~SQL)
      SELECT CASE #{cases.join(' ')} END AS bucket,
             COUNT(*) AS claims,
             SUM(amount_cents) AS amount_total_cents,
             SUM(recoverable_cents) AS recoverable_total_cents,
             SUM(CASE WHEN #{DISPUTABLE} THEN 1 ELSE 0 END) AS disputable_claims
      FROM deductions
      CROSS JOIN (SELECT MAX(as_of_date) AS as_of FROM world_clock) w
      WHERE #{where}
      GROUP BY 1
    SQL
    found = rows.index_by { |row| int(row["bucket"]) }
    spec.each_with_index.map do |(label, _, _), index|
      group(found.fetch(index, {}), nil).merge(bucket: label)
    end
  end

  def group(row, key_column)
    entry = key_column ? { key: row[key_column] } : {}
    entry.merge(
      claims: int(row["claims"]),
      amount: money(row["amount_total_cents"]),
      recoverable: money(row["recoverable_total_cents"]),
      disputable_claims: int(row["disputable_claims"])
    )
  end

  def one(sql)
    @warehouse.select(sql).first || {}
  end

  def bounded(value, name, low, high)
    number = Integer(value.to_s, 10)
    raise ArgumentError unless number.between?(low, high)

    number
  rescue ArgumentError, TypeError
    raise BadRequest, "#{name} must be a whole number from #{low} to #{high}"
  end

  def int(value)
    value.nil? ? 0 : Integer(value.to_s, 10)
  end

  # Whole cents to an exact decimal string, the same way the main app returns money.
  def money(cents)
    cents = int(cents)
    format("%s%d.%02d", cents.negative? ? "-" : "", cents.abs / 100, cents.abs % 100)
  end
end
