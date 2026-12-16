require "json"
require "net/http"
require "securerandom"
require "zlib"

module SnowflakeSqlApi
  # Runs one statement at a time through POST /api/v2/statements and returns rows as hashes
  # with lower-case column names. Handles the three ways an answer comes back: at once (200),
  # still running (202, polled), or split into extra partitions.
  class Client
    POLL_INTERVAL = 0.5
    MAX_WAIT = 120
    USER_AGENT = "cpg-deductions-api/1.0"

    def initialize(config, key_pair: KeyPair.new(config), sleeper: ->(seconds) { sleep(seconds) })
      @config = config
      @key_pair = key_pair
      @sleeper = sleeper
    end

    # bindings: positional values for the statement's ? marks. Sent as text, so the SQL casts them.
    def query(sql, bindings: [])
      body = {
        statement: sql,
        timeout: MAX_WAIT,
        warehouse: @config.warehouse,
        database: @config.database,
        schema: @config.schema,
        role: @config.role
      }
      body[:bindings] = bind(bindings) if bindings.any?
      path = "/api/v2/statements?requestId=#{SecureRandom.uuid}"
      response = request(Net::HTTP::Post.new(path), body.to_json)
      result = wait_for(response)
      rows_from(result)
    end

    private

    def bind(values)
      values.each_with_index.to_h do |value, index|
        [ (index + 1).to_s, { type: "TEXT", value: value.nil? ? nil : value.to_s } ]
      end
    end

    def wait_for(response)
      waited = 0.0
      loop do
        case response
        when Net::HTTPOK
          return parse(response)
        when Net::HTTPAccepted, Net::HTTPTooManyRequests
          handle = parse(response)["statementHandle"]
          raise QueryError, "Snowflake did not return a statement handle" if handle.blank?
          raise QueryError, "Snowflake did not finish within #{MAX_WAIT} seconds" if waited >= MAX_WAIT

          @sleeper.call(POLL_INTERVAL)
          waited += POLL_INTERVAL
          response = request(Net::HTTP::Get.new("/api/v2/statements/#{handle}"))
        when Net::HTTPUnauthorized, Net::HTTPForbidden
          raise AuthError, "Snowflake refused the sign-in (#{response.code}): #{failure_message(response)}"
        else
          raise QueryError, "Snowflake error #{response.code}: #{failure_message(response)}"
        end
      end
    end

    def rows_from(result)
      meta = result.fetch("resultSetMetaData", {})
      names = meta.fetch("rowType", []).map { |column| column.fetch("name").downcase }
      data = result.fetch("data", []).dup
      partitions = meta.fetch("partitionInfo", []).size
      (1...partitions).each do |index|
        extra = request(Net::HTTP::Get.new("/api/v2/statements/#{result.fetch('statementHandle')}?partition=#{index}"))
        raise QueryError, "Snowflake error #{extra.code} reading partition #{index}" unless extra.is_a?(Net::HTTPOK)

        data.concat(parse(extra).fetch("data"))
      end
      data.map { |values| names.zip(values).to_h }
    end

    def request(request, body = nil)
      request["Authorization"] = "Bearer #{@key_pair.token}"
      request["X-Snowflake-Authorization-Token-Type"] = "KEYPAIR_JWT"
      request["Accept"] = "application/json"
      request["User-Agent"] = USER_AGENT
      if body
        request["Content-Type"] = "application/json"
        request.body = body
      end
      http.request(request)
    rescue SocketError, SystemCallError, Net::OpenTimeout, Net::ReadTimeout, OpenSSL::SSL::SSLError => error
      raise Error, "Could not reach #{@config.host}: #{error.class}"
    end

    def http
      Net::HTTP.new(@config.host, 443).tap do |http|
        http.use_ssl = true
        http.open_timeout = 10
        http.read_timeout = MAX_WAIT + 10
      end
    end

    def parse(response)
      text = response.body.to_s
      text = Zlib::GzipReader.new(StringIO.new(text)).read if response["Content-Encoding"] == "gzip" && text.start_with?("\x1F\x8B".b)
      JSON.parse(text)
    rescue JSON::ParserError
      raise QueryError, "Snowflake sent a reply that is not JSON (#{response.code})"
    end

    # Snowflake's own message, never the request (which carries the signed token).
    def failure_message(response)
      parsed = JSON.parse(response.body.to_s)
      [ parsed["code"], parsed["message"] ].compact.join(" ").presence || "no detail"
    rescue JSON::ParserError
      "no detail"
    end
  end
end
