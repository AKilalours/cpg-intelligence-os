select report_id, kind, code_version, dataset_version_id, body, created_at
from {{ source('eval', 'report') }}
