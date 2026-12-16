# Finds output names (the word after AS) that repeat a column of the warehouse tables.
module SqlNames
  TABLE_COLUMNS = (Deductions::Columns::ALL + %w[as_of_date]).freeze
  SQL_TYPES = %w[integer varchar text date number].freeze

  def self.outputs_named_like_columns(sql)
    names = sql.scan(/\bAS\s+([a-z_][a-z0-9_]*)/i).flatten.map(&:downcase)
    (names - SQL_TYPES) & TABLE_COLUMNS
  end
end
