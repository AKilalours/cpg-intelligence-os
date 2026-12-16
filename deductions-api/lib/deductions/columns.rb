module Deductions
  # The one column list shared by the CSV, the local SQLite table and the Snowflake table.
  # Money is whole cents everywhere, so sums are exact in every warehouse.
  module Columns
    ALL = %w[
      deduction_id claim_number partner store code code_family raw_reason
      amount_cents deduction_date dispute_deadline status verdict rule
      supported_cents recoverable_cents engine_version
    ].freeze

    INTEGER = %w[deduction_id amount_cents supported_cents recoverable_cents].freeze
    DATE = %w[deduction_date dispute_deadline].freeze
    NULLABLE = %w[raw_reason dispute_deadline supported_cents].freeze
  end
end
