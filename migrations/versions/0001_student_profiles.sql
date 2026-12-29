begin;

create table public.student_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  exam text not null check (exam = 'mpsc-group-c-prelims'),
  language text not null check (language in ('mr', 'en')),
  target_date date not null,
  daily_minutes integer not null check (daily_minutes between 15 and 480)
);

alter table public.student_profiles enable row level security;
revoke all on public.student_profiles from public, anon, authenticated;
grant select, insert, update on public.student_profiles to authenticated;

create policy students_read_own_profile on public.student_profiles
  for select to authenticated
  using ((select auth.uid()) = user_id and
    (select coalesce(auth.jwt() -> 'app_metadata' ->> 'app_role', 'student')) <> 'admin');

create policy students_insert_own_profile on public.student_profiles
  for insert to authenticated
  with check ((select auth.uid()) = user_id and
    (select coalesce(auth.jwt() -> 'app_metadata' ->> 'app_role', 'student')) <> 'admin');

create policy students_update_own_profile on public.student_profiles
  for update to authenticated
  using ((select auth.uid()) = user_id and
    (select coalesce(auth.jwt() -> 'app_metadata' ->> 'app_role', 'student')) <> 'admin')
  with check ((select auth.uid()) = user_id and
    (select coalesce(auth.jwt() -> 'app_metadata' ->> 'app_role', 'student')) <> 'admin');

commit;
