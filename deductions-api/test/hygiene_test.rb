require "test_helper"

# Keys and passwords must never land in this folder, even by accident.
class HygieneTest < ActiveSupport::TestCase
  test "no private key or password text in any file under deductions-api" do
    root = Rails.root
    files = Dir.glob("**/*", File::FNM_DOTMATCH, base: root).reject do |path|
      path.start_with?("vendor/", "tmp/", "log/", "storage/", ".bundle/", "test/hygiene_test.rb") ||
        File.directory?(root.join(path))
    end
    offenders = files.select do |path|
      text = File.binread(root.join(path))
      text.include?("PRIVATE KEY-----") || text.match?(/SNOWFLAKE_PASSWORD|password\s*[:=]\s*['"]\S/i)
    end
    assert_empty offenders
    refute files.any? { |path| path.end_with?(".p8", ".pem", "master.key") }
  end
end
