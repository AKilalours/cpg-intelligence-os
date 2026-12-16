# Picks where the deduction data is read from.
#   WAREHOUSE=local (default): the SQLite copy loaded from data/*.csv by bin/rails deductions:load_local
#   WAREHOUSE=snowflake: Snowflake through its SQL API, as the read-only role
module Warehouse
  Error = Class.new(StandardError)

  def self.current
    case ENV.fetch("WAREHOUSE", "local")
    when "local" then Local.new
    when "snowflake" then Snowflake.new(SnowflakeSqlApi::Config.from_env(role_env: "SNOWFLAKE_ROLE", default_role: "CPG_READER"))
    else raise Error, "WAREHOUSE must be local or snowflake"
    end
  end
end
