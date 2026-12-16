# This file is auto-generated from the current state of the database. Instead
# of editing this file, please use the migrations feature of Active Record to
# incrementally modify your database, and then regenerate this schema definition.
#
# This file is the source Rails uses to define your schema when running `bin/rails
# db:schema:load`. When creating a new database, `bin/rails db:schema:load` tends to
# be faster and is potentially less error prone than running all of your
# migrations from scratch. Old migrations may fail to apply correctly if those
# migrations use external dependencies or application code.
#
# It's strongly recommended that you check this file into your version control system.

ActiveRecord::Schema[8.1].define(version: 2026_12_15_000001) do
  create_table "deductions", primary_key: "deduction_id", force: :cascade do |t|
    t.string "claim_number", null: false
    t.string "partner", null: false
    t.string "store", null: false
    t.string "code", null: false
    t.string "code_family", null: false
    t.string "raw_reason"
    t.integer "amount_cents", null: false
    t.date "deduction_date", null: false
    t.date "dispute_deadline"
    t.string "status", null: false
    t.string "verdict", null: false
    t.string "rule", null: false
    t.integer "supported_cents"
    t.integer "recoverable_cents", null: false
    t.string "engine_version", null: false
    t.index ["partner", "claim_number"], name: "index_deductions_on_partner_and_claim_number", unique: true
    t.index ["store", "code"], name: "index_deductions_on_store_and_code"
  end

  create_table "world_clock", id: false, force: :cascade do |t|
    t.date "as_of_date", null: false
  end
end
