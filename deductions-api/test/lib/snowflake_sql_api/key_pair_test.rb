require "test_helper"
require "open3"

class SnowflakeKeyPairTest < ActiveSupport::TestCase
  include SnowflakeTestKey

  def decode(part) = JSON.parse(Base64.urlsafe_decode64(part + "=" * (-part.size % 4)))

  test "signs a one-hour token Snowflake can check with the user's public key" do
    with_test_key do |config, key|
      now = Time.utc(2026, 12, 15, 12)
      token = SnowflakeSqlApi::KeyPair.new(config, clock: -> { now }).token
      header, payload, signature = token.split(".")
      assert_equal({ "alg" => "RS256", "typ" => "JWT" }, decode(header))
      body = decode(payload)
      assert_equal "MYORG-MYACCT.CPG_SERVICE", body["sub"]
      assert_match(/\AMYORG-MYACCT\.CPG_SERVICE\.SHA256:[A-Za-z0-9+\/]{43}=\z/, body["iss"])
      assert_equal now.to_i, body["iat"]
      assert_operator body["exp"] - body["iat"], :<=, 3600
      assert key.public_key.verify(OpenSSL::Digest.new("SHA256"),
                                   Base64.urlsafe_decode64(signature + "=" * (-signature.size % 4)),
                                   "#{header}.#{payload}")
    end
  end

  test "fingerprint matches the openssl command line, which matches DESCRIBE USER" do
    with_test_key do |config, _key, path|
      out, status = Open3.capture2("openssl pkey -in #{path} -pubout -outform DER | openssl dgst -sha256 -binary | base64")
      skip "openssl command not available" unless status.success?
      assert_equal "SHA256:#{out.strip}", SnowflakeSqlApi::KeyPair.new(config).fingerprint
    end
  end

  test "the public key body is what ALTER USER expects: base64, no header lines" do
    with_test_key do |config, key|
      body = SnowflakeSqlApi::KeyPair.new(config).public_key_body
      refute_includes body, "-----"
      refute_includes body, "\n"
      assert_equal key.public_to_der, Base64.strict_decode64(body)
    end
  end

  test "a missing or unreadable key fails with a clear message" do
    with_test_key do |config, _key, path|
      File.write(path, "not a key")
      assert_raises(SnowflakeSqlApi::ConfigError) { SnowflakeSqlApi::KeyPair.new(config).token }
      File.delete(path)
      error = assert_raises(SnowflakeSqlApi::ConfigError) { SnowflakeSqlApi::KeyPair.new(config).token }
      assert_match(/No private key/, error.message)
    end
  end
end
