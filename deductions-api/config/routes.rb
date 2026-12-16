Rails.application.routes.draw do
  get "up" => "rails/health#show", as: :rails_health_check

  namespace :api do
    namespace :v1 do
      scope :deductions, controller: :deductions, as: :deductions do
        get "meta"
        get "summary"
        get "aging"
        get "breakdown"
        get "repeat_offenders"
      end
    end
  end
end
