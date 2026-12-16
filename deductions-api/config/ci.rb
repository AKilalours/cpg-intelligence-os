# Run using bin/ci (GitHub runs the same steps on every pull request)

CI.run do
  step "Setup", "bin/setup --skip-server"
  step "Data: CSV matches the recorded snapshot", "bin/export-snapshot --check"
  step "Style: RuboCop", "bin/rubocop"
  step "Security: Brakeman", "bin/brakeman --quiet --no-pager --exit-on-warn"
  step "Tests: Rails", "bin/rails test"
end
