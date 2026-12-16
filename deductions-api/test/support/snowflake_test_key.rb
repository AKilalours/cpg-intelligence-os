require "openssl"

# A throwaway key made fresh for each test run; it is never written into the repo.
module SnowflakeTestKey
  def with_test_key
    Dir.mktmpdir do |dir|
      key = OpenSSL::PKey::RSA.new(2048)
      path = File.join(dir, "key.p8")
      File.write(path, key.private_to_pem)
      config = SnowflakeSqlApi::Config.from_env(
        { "SNOWFLAKE_ACCOUNT" => "myorg-myacct", "SNOWFLAKE_PRIVATE_KEY_PATH" => path },
        role_env: "SNOWFLAKE_ROLE", default_role: "CPG_READER"
      )
      yield config, key, path
    end
  end
end
