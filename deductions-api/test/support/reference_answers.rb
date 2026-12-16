require "csv"
require "date"

# Answers worked out in plain Ruby straight from data/*.csv, with no SQL at all.
# The reports must agree with these; that is how the SQL is checked.
module ReferenceAnswers
  DATA = File.expand_path("../../data", __dir__)

  def csv_rows
    @csv_rows ||= CSV.read(File.join(DATA, "deductions.csv"), headers: true).map(&:to_h)
  end

  def as_of
    Date.iso8601(CSV.read(File.join(DATA, "world_clock.csv"), headers: true).first["as_of_date"])
  end

  def cents(row, column) = Integer(row[column], 10)
  def disputable?(row) = %w[invalid partially_valid].include?(row["verdict"])

  def money(total)
    format("%d.%02d", total / 100, total % 100)
  end

  def group_of(rows)
    {
      claims: rows.size,
      amount: money(rows.sum { |row| cents(row, "amount_cents") }),
      recoverable: money(rows.sum { |row| cents(row, "recoverable_cents") }),
      disputable_claims: rows.count { |row| disputable?(row) }
    }
  end

  def days_open(row) = (as_of - Date.iso8601(row["deduction_date"])).to_i
  def days_to_deadline(row) = (Date.iso8601(row["dispute_deadline"]) - as_of).to_i

  def reference_bucket(days, spec)
    spec.find { |_, low, high| (low.nil? || days >= low) && (high.nil? || days <= high) }.first
  end
end
