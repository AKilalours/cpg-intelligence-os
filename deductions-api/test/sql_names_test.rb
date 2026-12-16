require "test_helper"

# Snowflake reads a name in ORDER BY or HAVING as the SELECT's output when one is named that way,
# so `SUM(amount_cents) AS amount_cents ... ORDER BY SUM(amount_cents)` becomes a sum of a sum and
# fails there (error 002082), while SQLite runs it. Keep output names apart from column names in
# every query the app or the loader sends.
class SqlNamesTest < ActiveSupport::TestCase
  test "the checker spots an output named like a column" do
    assert_equal [ "amount_cents" ], SqlNames.outputs_named_like_columns("SELECT SUM(amount_cents) AS amount_cents FROM deductions")
    assert_empty SqlNames.outputs_named_like_columns("SELECT CAST(x AS INTEGER), SUM(amount_cents) AS amount_total_cents")
  end

  test "no query in app/ or lib/ names an output like a table column" do
    offenders = Dir[Rails.root.join("{app,lib}/**/*.{rb,rake}")].filter_map do |path|
      clash = SqlNames.outputs_named_like_columns(File.read(path))
      "#{Pathname(path).relative_path_from(Rails.root)}: #{clash.join(', ')}" if clash.any?
    end
    assert_empty offenders
  end
end
