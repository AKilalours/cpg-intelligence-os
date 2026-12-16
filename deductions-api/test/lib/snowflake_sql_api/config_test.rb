require "test_helper"

class SnowflakeConfigTest < ActiveSupport::TestCase
  def build_config(env, role_env: "SNOWFLAKE_ROLE", default_role: "CPG_READER")
    SnowflakeSqlApi::Config.from_env(env, role_env: role_env, default_role: default_role)
  end

  test "needs an account identifier and refuses odd ones" do
    assert_raises(SnowflakeSqlApi::ConfigError) { build_config({}) }
    assert_raises(SnowflakeSqlApi::ConfigError) { build_config({ "SNOWFLAKE_ACCOUNT" => "evil.com/x?" }) }
  end

  test "derives the host, upper-cases the token account and keeps defaults" do
    c = build_config({ "SNOWFLAKE_ACCOUNT" => "myorg-my_acct" })
    assert_equal "myorg-my-acct.snowflakecomputing.com", c.host
    assert_equal "MYORG-MY_ACCT", c.jwt_account
    assert_equal [ "CPG_SERVICE", "CPG_READER", "CPG_XS", "CPG", "DEDUCTIONS" ],
                 [ c.user, c.role, c.warehouse, c.database, c.schema ]
    assert c.private_key_path.end_with?(".config/cpg-deductions/snowflake_key.p8")
  end

  test "dots in an account locator become hyphens in the token" do
    assert_equal "XY12345-US-EAST-2", build_config({ "SNOWFLAKE_ACCOUNT" => "xy12345.us-east-2" }).jwt_account
  end

  test "the loader and the API sign in under different roles" do
    env = { "SNOWFLAKE_ACCOUNT" => "o-a" }
    assert_equal "CPG_LOADER", build_config(env, role_env: "SNOWFLAKE_LOADER_ROLE", default_role: "CPG_LOADER").role
    assert_equal "CPG_READER", build_config(env).role
    assert_equal "OTHER", build_config(env.merge("SNOWFLAKE_ROLE" => "OTHER")).role
  end
end
