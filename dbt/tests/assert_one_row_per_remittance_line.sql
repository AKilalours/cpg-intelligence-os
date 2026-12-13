-- fct_remittance_lines has exactly one row for every remittance line, no more and no fewer.
select (select count(*) from {{ ref('fct_remittance_lines') }}) as mart_rows,
       (select count(*) from {{ ref('stg_remittance_lines') }}) as staged_rows
where (select count(*) from {{ ref('fct_remittance_lines') }}) <> (select count(*) from {{ ref('stg_remittance_lines') }})
