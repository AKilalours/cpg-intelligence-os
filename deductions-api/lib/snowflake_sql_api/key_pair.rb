require "base64"
require "json"
require "openssl"

module SnowflakeSqlApi
  # Signs the short-lived token Snowflake accepts instead of a password (RS256 JWT, at most one hour).
  class KeyPair
    LIFETIME = 59 * 60

    def initialize(config, clock: -> { Time.now })
      @config = config
      @clock = clock
    end

    def private_key
      @private_key ||= begin
        path = @config.private_key_path
        raise ConfigError, "No private key at #{path}" unless File.file?(path)

        OpenSSL::PKey.read(File.read(path)).tap do |key|
          raise ConfigError, "#{path} is not an RSA private key" unless key.is_a?(OpenSSL::PKey::RSA) && key.private?
        end
      end
    rescue OpenSSL::PKey::PKeyError
      raise ConfigError, "#{path} is not a readable unencrypted private key"
    end

    # SHA256 of the public key's DER form, as Snowflake shows in DESCRIBE USER (RSA_PUBLIC_KEY_FP).
    def fingerprint
      "SHA256:#{Base64.strict_encode64(OpenSSL::Digest::SHA256.digest(private_key.public_to_der))}"
    end

    # The public key body to paste into ALTER USER ... SET RSA_PUBLIC_KEY.
    def public_key_body
      private_key.public_to_pem.lines.reject { |line| line.start_with?("-----") }.join.delete("\n")
    end

    def token
      now = @clock.call.to_i
      subject = "#{@config.jwt_account}.#{@config.user.upcase}"
      payload = { iss: "#{subject}.#{fingerprint}", sub: subject, iat: now, exp: now + LIFETIME }
      signing_input = [ { alg: "RS256", typ: "JWT" }, payload ].map { |part| encode(part.to_json) }.join(".")
      "#{signing_input}.#{encode(private_key.sign(OpenSSL::Digest.new("SHA256"), signing_input))}"
    end

    private

    def encode(bytes)
      Base64.urlsafe_encode64(bytes, padding: false)
    end
  end
end
