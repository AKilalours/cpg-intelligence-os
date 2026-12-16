class ApplicationController < ActionController::API
  rescue_from DeductionReport::BadRequest do |error|
    render json: { error: error.message }, status: :bad_request
  end

  # The warehouse could not answer. Say which one, never echo connection details.
  rescue_from Warehouse::Error, SnowflakeSqlApi::Error do |error|
    Rails.logger.error("warehouse error: #{error.message}")
    render json: { error: "The #{ENV.fetch('WAREHOUSE', 'local')} warehouse could not answer. Try again shortly." },
           status: :service_unavailable
  end

  private

  def report
    @report ||= DeductionReport.new(Warehouse.current)
  end

  # Snowflake bills by the second the warehouse is awake, so repeat questions are answered from
  # memory for a few minutes. Nothing is cached in tests or for the local warehouse.
  def cached(*key, &block)
    return block.call if ENV.fetch("WAREHOUSE", "local") == "local"

    Rails.cache.fetch([ "deductions", ENV["WAREHOUSE"], *key ], expires_in: 5.minutes, &block)
  end
end
