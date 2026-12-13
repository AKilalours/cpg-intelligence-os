select partner_id, name as partner_name, partner_type
from {{ source('ledger', 'trading_partner') }}
