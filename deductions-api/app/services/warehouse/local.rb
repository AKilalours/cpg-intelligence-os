module Warehouse
  # The SQLite database that Rails manages, filled from data/*.csv.
  class Local
    module Dialect
      def self.days_between(from, to)
        "CAST(julianday(#{to}) - julianday(#{from}) AS INTEGER)"
      end

      def self.date_text(expr)
        expr
      end
    end

    def name = "local"
    def dialect = Dialect

    def select(sql)
      ActiveRecord::Base.connection.select_all(sql).to_a
    end
  end
end
