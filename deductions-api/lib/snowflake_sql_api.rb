# A small client for Snowflake's SQL API: one HTTPS endpoint, signed in with a key pair.
# Chosen over a native driver so the service needs nothing installed beyond Ruby and the bundle.
module SnowflakeSqlApi
  Error = Class.new(StandardError)
  ConfigError = Class.new(Error)
  AuthError = Class.new(Error)
  QueryError = Class.new(Error)
end
