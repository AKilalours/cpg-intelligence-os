module Warehouse
  # Snowflake, read through its SQL API (HTTPS with key-pair sign-in, so there is no driver to install).
  class Snowflake
    module Dialect
      def self.days_between(from, to)
        "DATEDIFF('day', #{from}, #{to})"
      end

      def self.date_text(expr)
        "TO_VARCHAR(#{expr}, 'YYYY-MM-DD')"
      end
    end

    def initialize(config, client: SnowflakeSqlApi::Client.new(config))
      @client = client
    end

    def name = "snowflake"
    def dialect = Dialect

    def select(sql)
      @client.query(sql)
    rescue SnowflakeSqlApi::Error => error
      raise Warehouse::Error, error.message
    end
  end
end
