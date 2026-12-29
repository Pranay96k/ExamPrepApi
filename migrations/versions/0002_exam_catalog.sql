begin;

create table public.exam_catalog (
  slug text primary key check (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(slug) <= 80),
  draft jsonb not null check (jsonb_typeof(draft) = 'object'),
  draft_revision integer not null default 1 check (draft_revision > 0),
  published jsonb check (published is null or jsonb_typeof(published) = 'object'),
  published_version integer not null default 0 check (published_version >= 0),
  check ((published is null) = (published_version = 0))
);

alter table public.exam_catalog enable row level security;
revoke all on public.exam_catalog from public, anon, authenticated;
grant select, insert, update on public.exam_catalog to authenticated;

create policy catalog_admin_manage on public.exam_catalog
  for all to authenticated
  using ((select auth.jwt() -> 'app_metadata' ->> 'app_role') = 'admin'
    and (select auth.jwt() ->> 'aal') = 'aal2')
  with check ((select auth.jwt() -> 'app_metadata' ->> 'app_role') = 'admin'
    and (select auth.jwt() ->> 'aal') = 'aal2');

-- Expose only published snapshots. This view intentionally runs with its
-- owner's privileges so students never need read access to base-table drafts.
create view public.published_exams with (security_barrier = true) as
  select slug, published as content, published_version as version
  from public.exam_catalog
  where published is not null;

revoke all on public.published_exams from public, anon, authenticated;
grant select on public.published_exams to authenticated;

-- Preserve the existing exam and all student profiles. The seed has no syllabus
-- topics until a reviewer supplies and publishes them.
insert into public.exam_catalog (slug, draft, published, published_version)
values (
  'mpsc-group-c-prelims',
  '{"name":"MPSC Group C Preliminary","description":"","topics":[]}'::jsonb,
  '{"name":"MPSC Group C Preliminary","description":"","topics":[]}'::jsonb,
  1
);

alter table public.student_profiles drop constraint student_profiles_exam_check;
alter table public.student_profiles add constraint student_profiles_exam_fkey
  foreign key (exam) references public.exam_catalog (slug);

create function public.require_published_student_exam()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if not exists (select 1 from public.published_exams where slug = new.exam) then
    raise check_violation using message = 'Select a published exam';
  end if;
  return new;
end;
$$;

create trigger student_profile_published_exam
before insert or update of exam on public.student_profiles
for each row execute function public.require_published_student_exam();

notify pgrst, 'reload schema';
commit;
