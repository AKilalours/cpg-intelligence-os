ENV["RAILS_ENV"] ||= "test"
ENV["WAREHOUSE"] = "local"
require_relative "../config/environment"
require "rails/test_help"
require "webmock/minitest"

Dir[File.join(__dir__, "support", "*.rb")].each { |file| require file }

# Every test reads the same 312 claims, loaded once from data/*.csv.
Deductions::LocalLoad.run

module ActiveSupport
  class TestCase
    include ReferenceAnswers
  end
end
