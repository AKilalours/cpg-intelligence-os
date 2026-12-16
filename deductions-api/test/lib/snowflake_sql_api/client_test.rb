require "test_helper"

class SnowflakeClientTest < ActiveSupport::TestCase
  include SnowflakeTestKey

  HOST = "https://myorg-myacct.snowflakecomputing.com"

  def result(rows, names: %w[STORE CLAIMS], partitions: 1, handle: "h-1")
    {
      statementHandle: handle,
      resultSetMetaData: { rowType: names.map { |name| { name: name, type: "text" } },
                           partitionInfo: Array.new(partitions) { { rowCount: rows.size } } },
      data: rows
    }.to_json
  end

  def client(config)
    SnowflakeSqlApi::Client.new(config, sleeper: ->(_) { })
  end

  test "posts one statement with the read-only role and returns rows with lower-case names" do
    with_test_key do |config|
      stub = stub_request(:post, %r{\A#{HOST}/api/v2/statements\?requestId=[0-9a-f-]{36}\z})
        .with { |request|
          body = JSON.parse(request.body)
          request.headers["Authorization"].start_with?("Bearer ") &&
            request.headers["X-Snowflake-Authorization-Token-Type"] == "KEYPAIR_JWT" &&
            body.slice("role", "warehouse", "database", "schema") ==
              { "role" => "CPG_READER", "warehouse" => "CPG_XS", "database" => "CPG", "schema" => "DEDUCTIONS" } &&
            body["statement"] == "SELECT 1" && !body.key?("bindings")
        }
        .to_return(status: 200, body: result([ [ "CA_1", "3" ] ]))
      assert_equal [ { "store" => "CA_1", "claims" => "3" } ], client(config).query("SELECT 1")
      assert_requested stub
    end
  end

  test "sends bindings as text, with nil kept as null" do
    with_test_key do |config|
      stub_request(:post, %r{/api/v2/statements})
        .with { |request|
          JSON.parse(request.body)["bindings"] ==
            { "1" => { "type" => "TEXT", "value" => "a" }, "2" => { "type" => "TEXT", "value" => "5" },
              "3" => { "type" => "TEXT", "value" => nil } }
        }
        .to_return(status: 200, body: result([], names: []))
      assert_equal [], client(config).query("SELECT ?, ?, ?", bindings: [ "a", 5, nil ])
    end
  end

  test "waits for a statement that is still running, then reads its extra partitions" do
    with_test_key do |config|
      stub_request(:post, %r{/api/v2/statements}).to_return(status: 202, body: { statementHandle: "h-9" }.to_json)
      stub_request(:get, "#{HOST}/api/v2/statements/h-9")
        .to_return({ status: 202, body: { statementHandle: "h-9" }.to_json },
                   { status: 200, body: result([ [ "CA_1", "1" ] ], partitions: 2, handle: "h-9") })
      stub_request(:get, "#{HOST}/api/v2/statements/h-9?partition=1")
        .to_return(status: 200, body: { data: [ [ "TX_1", "2" ] ] }.to_json)
      rows = client(config).query("SELECT 1")
      assert_equal %w[CA_1 TX_1], rows.map { |row| row["store"] }
    end
  end

  test "a refused sign-in says so without echoing the token" do
    with_test_key do |config|
      stub_request(:post, %r{/api/v2/statements})
        .to_return(status: 401, body: { code: "390144", message: "JWT token is invalid." }.to_json)
      error = assert_raises(SnowflakeSqlApi::AuthError) { client(config).query("SELECT 1") }
      assert_match(/390144 JWT token is invalid/, error.message)
      refute_match(/Bearer|eyJ/, error.message)
    end
  end

  test "a SQL error carries Snowflake's message" do
    with_test_key do |config|
      stub_request(:post, %r{/api/v2/statements})
        .to_return(status: 422, body: { code: "002003", message: "Object 'DEDUCTIONS' does not exist." }.to_json)
      error = assert_raises(SnowflakeSqlApi::QueryError) { client(config).query("SELECT 1") }
      assert_match(/does not exist/, error.message)
    end
  end

  test "an unreachable host is an error, not a crash" do
    with_test_key do |config|
      stub_request(:post, %r{/api/v2/statements}).to_raise(SocketError)
      assert_raises(SnowflakeSqlApi::Error) { client(config).query("SELECT 1") }
    end
  end
end
