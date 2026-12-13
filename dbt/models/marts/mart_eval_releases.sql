-- Every scored report, numbered within its kind in the order it was recorded; the last one is current.
select report_id, kind, code_version, created_at,
       row_number() over (partition by kind order by created_at, report_id) as release_number,
       count(*) over (partition by kind) as releases_in_kind,
       row_number() over (partition by kind order by created_at desc, report_id desc) = 1 as is_latest
from {{ ref('stg_eval_reports') }}
