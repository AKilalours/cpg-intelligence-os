module Api
  module V1
    class DeductionsController < ApplicationController
      def meta
        render json: cached(:meta) { report.meta }
      end

      def summary
        render json: cached(:summary) { report.summary }
      end

      def aging
        render json: cached(:aging) { report.aging }
      end

      def breakdown
        by = params.fetch(:by, "store").to_s
        render json: cached(:breakdown, by) { report.breakdown(by) }
      end

      def repeat_offenders
        min_claims = params.fetch(:min_claims, 3)
        limit = params.fetch(:limit, 10)
        render json: cached(:repeat_offenders, min_claims.to_s, limit.to_s) {
          report.repeat_offenders(min_claims: min_claims, limit: limit)
        }
      end
    end
  end
end
