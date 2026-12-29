begin;

create table public.study_plan_preferences (
  student_id uuid not null references auth.users(id) on delete cascade,
  exam text not null references public.exam_catalog(slug),
  study_day date not null,
  daily_minutes integer check (daily_minutes between 15 and 480),
  focus_topic text check (focus_topic is null or length(trim(focus_topic)) between 1 and 160),
  primary key (student_id, exam, study_day)
);

alter table public.study_plan_preferences enable row level security;
revoke all on public.study_plan_preferences from public, anon, authenticated;
grant select, insert, update on public.study_plan_preferences to authenticated;

create policy study_plan_owner_read on public.study_plan_preferences for select to authenticated
  using (student_id = (select auth.uid()));
create policy study_plan_owner_insert on public.study_plan_preferences for insert to authenticated
  with check (
    student_id = (select auth.uid())
    and study_day = (now() at time zone 'Asia/Kolkata')::date
    and exists (select 1 from public.student_profiles s where s.user_id = student_id and s.exam = study_plan_preferences.exam)
  );
create policy study_plan_owner_update on public.study_plan_preferences for update to authenticated
  using (student_id = (select auth.uid()) and study_day = (now() at time zone 'Asia/Kolkata')::date)
  with check (
    student_id = (select auth.uid())
    and study_day = (now() at time zone 'Asia/Kolkata')::date
    and exists (select 1 from public.student_profiles s where s.user_id = student_id and s.exam = study_plan_preferences.exam)
  );
notify pgrst, 'reload schema';
commit;
