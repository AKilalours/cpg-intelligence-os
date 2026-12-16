require "test_helper"

class DeductionsControllerTest < ActionDispatch::IntegrationTest
  %w[meta summary aging breakdown repeat_offenders].each do |name|
    test "#{name} answers with JSON" do
      get "/api/v1/deductions/#{name}"
      assert_response :success
      assert_equal "application/json", response.media_type
    end
  end

  test "breakdown and repeat offenders take their parameters" do
    get "/api/v1/deductions/breakdown", params: { by: "code" }
    assert_equal %w[WG IA WP], response.parsed_body["groups"].map { |group| group["key"] }

    get "/api/v1/deductions/repeat_offenders", params: { min_claims: 5, limit: 2 }
    body = response.parsed_body
    assert_equal 5, body["min_claims"]
    assert_equal 2, body["offenders"].size
    assert body["offenders"].all? { |offender| offender["claims"] >= 5 }
  end

  test "bad parameters get a 400 that says what is allowed" do
    get "/api/v1/deductions/breakdown", params: { by: "password" }
    assert_response :bad_request
    assert_match(/store, code/, response.parsed_body["error"])

    get "/api/v1/deductions/repeat_offenders", params: { min_claims: "1;DROP" }
    assert_response :bad_request
  end

  test "a warehouse failure is a 503 that leaks no detail" do
    failing = Object.new
    def failing.name = "snowflake"
    def failing.dialect = Warehouse::Snowflake::Dialect
    def failing.select(_) = raise(Warehouse::Error, "secret detail about host x")
    original = Warehouse.method(:current)
    Warehouse.define_singleton_method(:current) { failing }
    begin
      get "/api/v1/deductions/summary"
    ensure
      Warehouse.define_singleton_method(:current, original)
    end
    assert_response :service_unavailable
    refute_match(/secret detail/, response.body)
  end

  test "health check is up" do
    get "/up"
    assert_response :success
  end
end
