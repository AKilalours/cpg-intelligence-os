require "csv"

module Deductions
  # Replaces the local SQLite copy with data/*.csv in one transaction.
  module LocalLoad
    def self.run(data_dir = Rails.root.join("data"))
      rows = CSV.read(File.join(data_dir, "deductions.csv"), headers: true).map do |row|
        row.to_h.to_h do |column, value|
          [ column, Columns::INTEGER.include?(column) && value ? Integer(value, 10) : value ]
        end
      end
      as_of = CSV.read(File.join(data_dir, "world_clock.csv"), headers: true).first.fetch("as_of_date")
      connection = ActiveRecord::Base.connection
      connection.transaction do
        connection.delete("DELETE FROM deductions")
        connection.delete("DELETE FROM world_clock")
        Deduction.insert_all!(rows)
        connection.insert("INSERT INTO world_clock (as_of_date) VALUES (#{connection.quote(as_of)})")
      end
      rows.size
    end
  end
end
