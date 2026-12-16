module SnowflakeSqlApi
  # Everything comes from the environment. Nothing secret is ever written to the repo:
  # the private key stays in a file outside it (SNOWFLAKE_PRIVATE_KEY_PATH).
  class Config
    DEFAULTS = {
      "SNOWFLAKE_USER" => "CPG_SERVICE",
      "SNOWFLAKE_WAREHOUSE" => "CPG_XS",
      "SNOWFLAKE_DATABASE" => "CPG",
      "SNOWFLAKE_SCHEMA" => "DEDUCTIONS",
      "SNOWFLAKE_PRIVATE_KEY_PATH" => File.join(Dir.home, ".config", "cpg-deductions", "snowflake_key.p8")
    }.freeze

    attr_reader :account, :user, :private_key_path, :role, :warehouse, :database, :schema, :host

    def self.from_env(env = ENV, role_env:, default_role:)
      read = ->(name) { env[name].presence || DEFAULTS[name] }
      account = env["SNOWFLAKE_ACCOUNT"].to_s.strip
      raise ConfigError, "SNOWFLAKE_ACCOUNT is not set (your account identifier, like MYORG-MYACCOUNT)" if account.empty?
      unless account.match?(/\A[A-Za-z0-9][A-Za-z0-9_.-]*\z/)
        raise ConfigError, "SNOWFLAKE_ACCOUNT should look like MYORG-MYACCOUNT"
      end

      new(
        account: account,
        user: read.("SNOWFLAKE_USER"),
        private_key_path: read.("SNOWFLAKE_PRIVATE_KEY_PATH"),
        role: env[role_env].presence || default_role,
        warehouse: read.("SNOWFLAKE_WAREHOUSE"),
        database: read.("SNOWFLAKE_DATABASE"),
        schema: read.("SNOWFLAKE_SCHEMA"),
        host: env["SNOWFLAKE_HOST"].presence || "#{account.downcase.tr('_.', '--')}.snowflakecomputing.com"
      )
    end

    def initialize(account:, user:, private_key_path:, role:, warehouse:, database:, schema:, host:)
      @account, @user, @private_key_path, @role = account, user, private_key_path, role
      @warehouse, @database, @schema, @host = warehouse, database, schema, host
    end

    # A copy that signs in under another role (the loader writes; the API only reads).
    def with_role(role)
      self.class.new(account:, user:, private_key_path:, role:, warehouse:, database:, schema:, host:)
    end

    # The JWT wants the account in upper case with dots turned into hyphens.
    def jwt_account
      account.upcase.tr(".", "-")
    end
  end
end
