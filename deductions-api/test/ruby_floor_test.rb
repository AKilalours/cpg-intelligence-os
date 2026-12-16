require "test_helper"
require "yaml"

# CI's oldest Ruby must be one that every locked gem installs on. A matrix Ruby the lockfile
# rejects only fails on GitHub, after the push, so this checks it on any machine first.
# (No `ruby` line in the Gemfile: it writes the local Ruby into Gemfile.lock, and Brakeman
# then judges that Ruby instead of the one actually running.)
class RubyFloorTest < ActiveSupport::TestCase
  WORKFLOW = Rails.root.join("../.github/workflows/deductions-api.yml")

  def matrix_rubies
    YAML.safe_load_file(WORKFLOW).dig("jobs", "rails", "strategy", "matrix", "ruby-version").map { |v| Gem::Version.new(v) }
  end

  test "every locked gem installs on the oldest CI Ruby" do
    oldest = matrix_rubies.min
    blocked = Bundler.definition.specs.reject { |spec| spec.required_ruby_version.satisfied_by?(oldest) }
    assert_empty blocked.map { |spec| "#{spec.name} #{spec.version} needs Ruby #{spec.required_ruby_version}" },
      "CI's oldest Ruby is #{oldest}"
  end
end
