# Stands in for Snowflake in tests. It takes the Snowflake dialect's SQL, turns the two
# Snowflake-only functions back into SQLite, runs it on the local copy, and answers the way the
# SQL API does: upper-case column names (lower-cased by the client) and every value as text.
# This proves the report only differs between warehouses in those two functions. It does not
# prove Snowflake accepts the SQL; bin/rails snowflake:parity checks that against a real account.
#
# It also refuses one thing Snowflake refuses and SQLite allows: an output named like a table
# column (SUM(amount_cents) AS amount_cents). Snowflake then reads amount_cents in ORDER BY or
# HAVING as the output, and SUM(amount_cents) there fails as a sum of a sum (error 002082).
class SnowflakeShapedClient
  attr_reader :statements

  def initialize
    @statements = []
  end

  def query(sql, bindings: [])
    raise ArgumentError, "reads take no bindings" if bindings.any?

    @statements << sql
    clash = SqlNames.outputs_named_like_columns(sql)
    raise "Snowflake would misread these output names as columns: #{clash.join(', ')}" if clash.any?
    sqlite = sql
      .gsub(/DATEDIFF\('day', ([\w.]+), ([\w.]+)\)/) { "CAST(julianday(#{$2}) - julianday(#{$1}) AS INTEGER)" }
      .gsub(/TO_VARCHAR\(([^,()]+(?:\([^()]*\))?), 'YYYY-MM-DD'\)/) { $1 }
    raise "untranslated Snowflake function in: #{sqlite}" if sqlite.match?(/DATEDIFF|TO_VARCHAR/)

    ActiveRecord::Base.connection.select_all(sqlite).to_a.map do |row|
      row.to_h { |name, value| [ name.downcase, value.nil? ? nil : value.to_s ] }
    end
  end
end
