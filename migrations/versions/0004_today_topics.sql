begin;

alter table public.practice_papers add column topic text
  check (topic is null or length(trim(topic)) between 1 and 160);
grant insert (topic) on public.practice_papers to authenticated;

create function public.require_current_practice_topic()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.topic is not null and not exists (
    select 1 from public.published_exams e
    cross join lateral jsonb_array_elements(e.content->'topics') t
    where e.slug = new.exam and t->>'title' = new.topic
  ) then
    raise check_violation using message = 'Choose a topic from the current published syllabus';
  end if;
  return new;
end;
$$;

create trigger practice_topic_current
before insert or update of published_at on public.practice_papers
for each row execute function public.require_current_practice_topic();

create or replace view public.published_practice_papers with (security_barrier = true) as
  select p.id, p.exam, p.title, p.paper_year, p.source_reference, p.published_at,
         jsonb_array_length(p.questions) as question_count,
         (select jsonb_agg(jsonb_build_object('prompt', q.value->'prompt', 'options', q.value->'options') order by q.n)
          from jsonb_array_elements(p.questions) with ordinality as q(value,n)) as questions,
         p.topic
  from public.practice_papers p
  where p.published_at is not null;

create view public.student_practice_papers with (security_invoker = true) as
  select p.id, p.exam, p.title, p.paper_year, p.source_reference, p.published_at, p.question_count, p.topic,
         r.submitted_at, r.correct, r.incorrect, r.skipped
  from public.published_practice_papers p
  left join public.practice_results r on r.paper_id = p.id and r.student_id = (select auth.uid());

revoke all on public.student_practice_papers from public, anon, authenticated;
grant select on public.student_practice_papers to authenticated;

create function public.student_today()
returns table (
  profile jsonb, syllabus jsonb, progress jsonb, topics jsonb,
  recommended jsonb, latest jsonb
)
language sql stable security invoker set search_path = '' as $$
  with selected as (
    select s.exam, s.language, s.target_date, s.daily_minutes, e.content, e.version
    from public.student_profiles s
    join public.published_exams e on e.slug = s.exam
    where s.user_id = (select auth.uid())
  ),
  papers as (
    select p.* from public.student_practice_papers p join selected s on s.exam = p.exam
  ),
  totals as (
    select count(submitted_at) as attempts,
           count(*) filter (where (submitted_at at time zone 'Asia/Kolkata')::date =
                                  (now() at time zone 'Asia/Kolkata')::date) as today_attempts,
           coalesce(sum(correct), 0) as correct,
           coalesce(sum(correct + incorrect), 0) as answered,
           coalesce(sum(skipped), 0) as skipped
    from papers
  ),
  by_topic as (
    select topic, count(*) as available, count(submitted_at) as attempts,
           coalesce(sum(correct), 0) as correct, coalesce(sum(correct + incorrect), 0) as answered
    from papers where topic is not null group by topic
  ),
  current_topics as (
    select topic.value->>'title' as title, topic.ordinality as position,
           coalesce(t.available, 0) as available, coalesce(t.attempts, 0) as attempts,
           coalesce(t.correct, 0) as correct, coalesce(t.answered, 0) as answered
    from selected s cross join lateral jsonb_array_elements(s.content->'topics') with ordinality topic
    left join by_topic t on t.topic = topic.value->>'title'
  ),
  next_paper as (
    select p.id, p.title, p.topic, p.question_count
    from papers p left join current_topics t on t.title = p.topic
    where p.submitted_at is null and (p.topic is null or t.title is not null)
    order by (p.topic is null), coalesce(t.attempts, 0),
             coalesce(t.correct::numeric / nullif(t.answered, 0), 0),
             p.question_count, p.published_at, p.id
    limit 1
  ),
  latest_paper as (
    select p.id, p.title, p.topic, p.question_count, p.submitted_at, p.correct, p.incorrect, p.skipped
    from papers p where p.submitted_at is not null
    order by p.submitted_at desc, p.id limit 1
  )
  select jsonb_build_object('exam', s.exam, 'language', s.language,
                            'target_date', s.target_date, 'daily_minutes', s.daily_minutes),
         jsonb_build_object('name', s.content->>'name', 'version', s.version),
         to_jsonb(total),
         coalesce((select jsonb_agg(to_jsonb(t) order by t.position) from current_topics t), '[]'::jsonb),
         (select to_jsonb(p) from next_paper p),
         (select to_jsonb(p) from latest_paper p)
  from selected s cross join totals total;
$$;

revoke all on function public.student_today() from public, anon, authenticated;
grant execute on function public.student_today() to authenticated;
notify pgrst, 'reload schema';
commit;
