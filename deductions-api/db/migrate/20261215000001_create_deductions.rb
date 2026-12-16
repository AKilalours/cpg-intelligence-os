class CreateDeductions < ActiveRecord::Migration[8.1]
  def change
    create_table :deductions, id: false do |t|
      t.integer :deduction_id, null: false, primary_key: true
      t.string :claim_number, null: false
      t.string :partner, null: false
      t.string :store, null: false
      t.string :code, null: false
      t.string :code_family, null: false
      t.string :raw_reason
      t.integer :amount_cents, null: false
      t.date :deduction_date, null: false
      t.date :dispute_deadline
      t.string :status, null: false
      t.string :verdict, null: false
      t.string :rule, null: false
      t.integer :supported_cents
      t.integer :recoverable_cents, null: false
      t.string :engine_version, null: false
    end
    add_index :deductions, [ :partner, :claim_number ], unique: true
    add_index :deductions, [ :store, :code ]

    create_table :world_clock, id: false do |t|
      t.date :as_of_date, null: false
    end
  end
end
