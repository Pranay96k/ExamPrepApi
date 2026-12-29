begin;

create table public.practice_papers (
  id uuid primary key default gen_random_uuid(),
  exam text not null references public.exam_catalog(slug),
  title text not null check (length(trim(title)) between 1 and 160),
  paper_year integer check (paper_year between 1900 and 2100),
  source_reference text not null check (length(trim(source_reference)) between 1 and 500),
  key_reference text not null check (length(trim(key_reference)) between 1 and 500),
  reuse_basis text not null check (length(trim(reuse_basis)) between 1 and 500),
  content_hash text not null check (content_hash ~ '^[a-f0-9]{64}$'),
  questions jsonb not null check (jsonb_typeof(questions) = 'array' and jsonb_array_length(questions) between 1 and 200),
  imported_by uuid not null default auth.uid(),
  imported_at timestamptz not null default now(),
  reviewed_by uuid,
  published_at timestamptz,
  unique(exam, content_hash),
  check ((reviewed_by is null) = (published_at is null))
);

alter table public.practice_papers enable row level security;
revoke all on public.practice_papers from public, anon, authenticated;
grant select on public.practice_papers to authenticated;
grant insert (exam, title, paper_year, source_reference, key_reference, reuse_basis, content_hash, questions)
  on public.practice_papers to authenticated;

create policy practice_paper_admin_read on public.practice_papers for select to authenticated
  using ((select auth.jwt()->'app_metadata'->>'app_role') = 'admin' and (select auth.jwt()->>'aal') = 'aal2');
create policy practice_paper_admin_import on public.practice_papers for insert to authenticated
  with check ((select auth.jwt()->'app_metadata'->>'app_role') = 'admin' and (select auth.jwt()->>'aal') = 'aal2'
    and (select auth.uid()) = imported_by and published_at is null and reviewed_by is null);

create view public.published_practice_papers with (security_barrier = true) as
  select p.id, p.exam, p.title, p.paper_year, p.source_reference, p.published_at,
         jsonb_array_length(p.questions) as question_count,
         (select jsonb_agg(jsonb_build_object('prompt', q.value->'prompt', 'options', q.value->'options') order by q.n)
          from jsonb_array_elements(p.questions) with ordinality as q(value,n)) as questions
  from public.practice_papers p
  where p.published_at is not null;

revoke all on public.published_practice_papers from public, anon, authenticated;
grant select on public.published_practice_papers to authenticated;

create table public.practice_results (
  paper_id uuid not null references public.practice_papers(id),
  student_id uuid not null references auth.users(id) on delete cascade,
  submitted_at timestamptz not null default now(),
  correct integer not null,
  incorrect integer not null,
  skipped integer not null,
  breakdown jsonb not null,
  primary key (paper_id, student_id)
);
alter table public.practice_results enable row level security;
revoke all on public.practice_results from public, anon, authenticated;
grant select on public.practice_results to authenticated;
create policy practice_result_owner on public.practice_results for select to authenticated
  using ((select auth.uid()) = student_id);

create function public.publish_practice_paper(p_paper uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  if auth.uid() is null or coalesce(auth.jwt()->'app_metadata'->>'app_role', '') <> 'admin'
      or coalesce(auth.jwt()->>'aal', '') <> 'aal2' then
    raise insufficient_privilege;
  end if;
  update public.practice_papers set published_at = now(), reviewed_by = auth.uid()
  where id = p_paper and published_at is null;
  if found then return true; end if;
  return exists(select 1 from public.practice_papers where id = p_paper and published_at is not null);
end;
$$;

create function public.submit_practice_paper(p_paper uuid, p_answers jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  paper_questions jsonb;
begin
  if actor is null or coalesce(auth.jwt()->'app_metadata'->>'app_role', '') = 'admin' then
    raise insufficient_privilege;
  end if;
  select p.questions into paper_questions from public.practice_papers p
    join public.student_profiles s on s.exam = p.exam and s.user_id = actor
    where p.id = p_paper and p.published_at is not null;
  if not found then return false; end if;
  if p_answers is null or jsonb_typeof(p_answers) <> 'array' then
    raise invalid_parameter_value;
  end if;
  if jsonb_array_length(p_answers) <> jsonb_array_length(paper_questions)
    or exists(select 1 from jsonb_array_elements(p_answers) a
      where a <> 'null'::jsonb and a not in ('"A"'::jsonb,'"B"'::jsonb,'"C"'::jsonb,'"D"'::jsonb)) then
    raise invalid_parameter_value;
  end if;

  insert into public.practice_results(paper_id, student_id, correct, incorrect, skipped, breakdown)
  select p_paper, actor,
    count(*) filter (where answer = key),
    count(*) filter (where answer is not null and answer <> key),
    count(*) filter (where answer is null),
    jsonb_agg(jsonb_build_object('selected',answer,'correct_answer',key) order by n)
  from (
    select q.n, p_answers->>(q.n::integer - 1) as answer, q.value->>'answer' as key
    from jsonb_array_elements(paper_questions) with ordinality q(value,n)
  ) scored
  on conflict (paper_id, student_id) do nothing;
  return true;
end;
$$;

revoke all on function public.publish_practice_paper(uuid) from public, anon, authenticated;
revoke all on function public.submit_practice_paper(uuid,jsonb) from public, anon, authenticated;
grant execute on function public.publish_practice_paper(uuid) to authenticated;
grant execute on function public.submit_practice_paper(uuid,jsonb) to authenticated;
notify pgrst, 'reload schema';
commit;
