-- =================================================================
-- Готовые SQL-запросы для просмотра данных Hunter в SQLTools.
-- Кликайте «Run on active connection» над нужным запросом.
-- =================================================================


-- 1. Сводка: сколько лидов на каждой стадии воронки
SELECT stage, count(*) AS cnt
FROM leads
GROUP BY stage
ORDER BY cnt DESC;


-- 2. Распределение по ОКВЭД
SELECT okved_main, count(*) AS cnt
FROM leads
GROUP BY okved_main
ORDER BY cnt DESC;


-- 3. Все рекламные агентства (потенциальные реселлеры)
SELECT inn, name, opf_short, address
FROM leads
WHERE okved_main = '73.11' AND stage = 'discovered'
ORDER BY name;


-- 4. Все управленческие консалтинги
SELECT inn, name, opf_short, address
FROM leads
WHERE okved_main = '70.22' AND stage = 'discovered'
ORDER BY name;


-- 5. Кого отсеял ICP-фильтр и почему
-- (причины пока не сохраняются, видны только в логах прогона)
SELECT inn, name, okved_main, registration_date::date AS reg_date
FROM leads
WHERE stage = 'rejected_by_icp'
ORDER BY registration_date DESC;


-- 6. JSONB: посмотреть features конкретного лида
SELECT inn, name, jsonb_pretty(features) AS features_pretty
FROM leads
WHERE stage = 'discovered'
LIMIT 3;


-- 7. JSONB: посчитать score на лету в SQL
-- (демонстрация — в проде это делает scorer.py, см. ICP §4.5)
SELECT
  inn,
  substring(name, 1, 40) AS name,
  okved_main,
  (
      CASE WHEN (features->>'has_active_vacancy_sales')::bool THEN 20 ELSE 0 END +
      CASE WHEN (features->>'paid_ads_active')::bool          THEN 10 ELSE 0 END +
      CASE WHEN (features->>'has_jivosite')::bool             THEN 15 ELSE 0 END +
      CASE WHEN (features->>'site_alive')::bool               THEN 15 ELSE 0 END +
      CASE WHEN (features->>'has_whatsapp_button')::bool      THEN 10 ELSE 0 END +
      CASE WHEN (features->>'has_form')::bool                 THEN 10 ELSE 0 END +
      CASE WHEN (features->>'has_acquiring')::bool            THEN  5 ELSE 0 END +
      CASE WHEN (features->>'tenchat_active')::bool           THEN 10 ELSE 0 END +
      CASE WHEN (features->>'reviews_2gis_10plus')::bool      THEN 10 ELSE 0 END +
      CASE WHEN (features->>'corp_email')::bool               THEN  5 ELSE 0 END +
      CASE WHEN (features->>'phone_present')::bool            THEN  5 ELSE 0 END +
      CASE WHEN (features->>'okved_high_priority')::bool      THEN 15 ELSE 0 END +
      CASE WHEN (features->>'revenue_in_range')::bool         THEN 10 ELSE 0 END +
      CASE WHEN (features->>'employees_in_range')::bool       THEN  5 ELSE 0 END
  ) AS score
FROM leads
WHERE stage = 'discovered'
ORDER BY score DESC, name
LIMIT 20;


-- 8. У кого вообще есть телефон/email из DaData
SELECT inn, name, phone, email
FROM leads
WHERE stage = 'discovered' AND (phone IS NOT NULL OR email IS NOT NULL)
LIMIT 20;


-- 9. Старейшие компании (как косвенная мера стабильности)
SELECT
  inn, name, okved_main,
  registration_date::date AS reg_date,
  date_part('year', age(now(), registration_date))::int AS age_years
FROM leads
WHERE stage = 'discovered' AND registration_date IS NOT NULL
ORDER BY registration_date
LIMIT 10;


-- 10. Полная карточка одного лида (замените ИНН на свой)
SELECT
  inn, name, name_full, ogrn, kpp, opf_short,
  okved_main, okveds_extra,
  revenue_rub, employees,
  address, phone, email, website,
  state_status, registration_date::date AS reg_date,
  features, weights_version,
  stage, is_potential_reseller,
  created_at::timestamp(0) AS created,
  updated_at::timestamp(0) AS updated
FROM leads
WHERE inn = '7729130191';
