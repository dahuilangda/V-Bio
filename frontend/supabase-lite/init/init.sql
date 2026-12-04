create extension if not exists pgcrypto;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    CREATE ROLE anon NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    CREATE ROLE authenticated NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    CREATE ROLE service_role NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticator') THEN
    CREATE ROLE authenticator NOINHERIT LOGIN PASSWORD 'authenticator';
  END IF;
END
$$;

GRANT anon TO authenticator;
GRANT authenticated TO authenticator;
GRANT service_role TO authenticator;
-- 服务角色读写全部行，不受行级安全约束。
ALTER ROLE service_role BYPASSRLS;

create table if not exists public.app_users (
  id uuid primary key default gen_random_uuid(),
  username text not null,
  name text not null default '',
  email text,
  avatar_url text,
  password_hash text not null default '',
  is_admin boolean not null default false,
  last_login_at timestamptz,
  deleted_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.app_users add column if not exists username text;
alter table public.app_users add column if not exists name text;
alter table public.app_users add column if not exists email text;
alter table public.app_users add column if not exists avatar_url text;
alter table public.app_users add column if not exists password_hash text;
alter table public.app_users add column if not exists is_admin boolean;
alter table public.app_users add column if not exists last_login_at timestamptz;
alter table public.app_users add column if not exists deleted_at timestamptz;
alter table public.app_users add column if not exists created_at timestamptz;
alter table public.app_users add column if not exists updated_at timestamptz;

update public.app_users
set username = lower(
  regexp_replace(
    coalesce(
      nullif(name, ''),
      nullif(split_part(coalesce(email, ''), '@', 1), ''),
      'user_' || substring(id::text, 1, 8)
    ),
    '[^a-zA-Z0-9_.-]',
    '_',
    'g'
  )
)
where username is null or username = '';

update public.app_users
set name = username
where name is null or name = '';

update public.app_users
set password_hash = ''
where password_hash is null;

update public.app_users
set is_admin = false
where is_admin is null;

update public.app_users
set created_at = now()
where created_at is null;

update public.app_users
set updated_at = now()
where updated_at is null;

alter table public.app_users alter column username set not null;
alter table public.app_users alter column name set not null;
alter table public.app_users alter column password_hash set not null;
alter table public.app_users alter column is_admin set not null;
alter table public.app_users alter column created_at set not null;
alter table public.app_users alter column updated_at set not null;

create unique index if not exists idx_app_users_username on public.app_users (lower(username));
create index if not exists idx_app_users_created_at on public.app_users (created_at asc);

create table if not exists public.projects (
  id uuid primary key default gen_random_uuid(),
  user_id uuid,
  name text not null,
  summary text not null default '',
  backend text not null default 'boltz',
  use_msa boolean not null default true,
  protein_sequence text not null default '',
  ligand_smiles text not null default '',
  color_mode text not null default 'alphafold',
  task_type text not null default 'Boltz-2 Prediction',
  task_id text not null default '',
  task_state text not null default 'DRAFT',
  status_text text not null default 'Ready for input',
  error_text text not null default '',
  confidence jsonb not null default '{}'::jsonb,
  affinity jsonb not null default '{}'::jsonb,
  submitted_at timestamptz,
  completed_at timestamptz,
  duration_seconds double precision,
  structure_name text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  deleted_at timestamptz
);

create table if not exists public.project_tasks (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null,
  name text not null default '',
  summary text not null default '',
  task_id text not null default '',
  task_state text not null default 'DRAFT',
  status_text text not null default 'Ready for input',
  error_text text not null default '',
  backend text not null default 'boltz',
  seed integer,
  protein_sequence text not null default '',
  ligand_smiles text not null default '',
  components jsonb not null default '[]'::jsonb,
  constraints jsonb not null default '[]'::jsonb,
  properties jsonb not null default '{}'::jsonb,
  confidence jsonb not null default '{}'::jsonb,
  affinity jsonb not null default '{}'::jsonb,
  structure_name text not null default '',
  submitted_at timestamptz,
  completed_at timestamptz,
  duration_seconds double precision,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.projects add column if not exists user_id uuid;
alter table public.projects alter column backend set default 'boltz';
alter table public.project_tasks add column if not exists project_id uuid;
alter table public.project_tasks add column if not exists name text;
alter table public.project_tasks add column if not exists summary text;
alter table public.project_tasks add column if not exists task_id text;
alter table public.project_tasks add column if not exists task_state text;
alter table public.project_tasks add column if not exists status_text text;
alter table public.project_tasks add column if not exists error_text text;
alter table public.project_tasks add column if not exists backend text;
alter table public.project_tasks add column if not exists seed integer;
alter table public.project_tasks add column if not exists protein_sequence text;
alter table public.project_tasks add column if not exists ligand_smiles text;
alter table public.project_tasks add column if not exists components jsonb;
alter table public.project_tasks add column if not exists constraints jsonb;
alter table public.project_tasks add column if not exists properties jsonb;
alter table public.project_tasks add column if not exists confidence jsonb;
alter table public.project_tasks add column if not exists affinity jsonb;
alter table public.project_tasks add column if not exists structure_name text;
alter table public.project_tasks add column if not exists submitted_at timestamptz;
alter table public.project_tasks add column if not exists completed_at timestamptz;
alter table public.project_tasks add column if not exists duration_seconds double precision;
alter table public.project_tasks add column if not exists created_at timestamptz;
alter table public.project_tasks add column if not exists updated_at timestamptz;
alter table public.project_tasks alter column project_id set not null;
alter table public.project_tasks alter column name set default '';
alter table public.project_tasks alter column summary set default '';
alter table public.project_tasks alter column task_id set default '';
alter table public.project_tasks alter column task_state set default 'DRAFT';
alter table public.project_tasks alter column status_text set default 'Ready for input';
alter table public.project_tasks alter column error_text set default '';
alter table public.project_tasks alter column backend set default 'boltz';
alter table public.project_tasks alter column protein_sequence set default '';
alter table public.project_tasks alter column ligand_smiles set default '';
alter table public.project_tasks alter column components set default '[]'::jsonb;
alter table public.project_tasks alter column constraints set default '[]'::jsonb;
alter table public.project_tasks alter column properties set default '{}'::jsonb;
alter table public.project_tasks alter column confidence set default '{}'::jsonb;
alter table public.project_tasks alter column affinity set default '{}'::jsonb;
alter table public.project_tasks alter column structure_name set default '';
alter table public.project_tasks alter column created_at set default now();
alter table public.project_tasks alter column updated_at set default now();

update public.project_tasks set task_id = '' where task_id is null;
update public.project_tasks set name = '' where name is null;
update public.project_tasks set summary = '' where summary is null;
update public.project_tasks set task_state = 'DRAFT' where task_state is null or task_state = '';
update public.project_tasks set status_text = 'Ready for input' where status_text is null;
update public.project_tasks set error_text = '' where error_text is null;
update public.project_tasks set backend = 'boltz' where backend is null or backend = '';
update public.project_tasks set protein_sequence = '' where protein_sequence is null;
update public.project_tasks set ligand_smiles = '' where ligand_smiles is null;
update public.project_tasks set components = '[]'::jsonb where components is null;
update public.project_tasks set constraints = '[]'::jsonb where constraints is null;
update public.project_tasks set properties = '{}'::jsonb where properties is null;
update public.project_tasks set confidence = '{}'::jsonb where confidence is null;
update public.project_tasks set affinity = '{}'::jsonb where affinity is null;
update public.project_tasks set structure_name = '' where structure_name is null;
update public.project_tasks set created_at = now() where created_at is null;
update public.project_tasks set updated_at = now() where updated_at is null;
-- Compact oversized confidence payloads. Full PAE matrices are not needed by current UI views.
update public.project_tasks
set confidence = confidence - 'pae'
where jsonb_typeof(confidence->'pae') = 'array';

alter table public.project_tasks alter column task_id set not null;
alter table public.project_tasks alter column name set not null;
alter table public.project_tasks alter column summary set not null;
alter table public.project_tasks alter column task_state set not null;
alter table public.project_tasks alter column status_text set not null;
alter table public.project_tasks alter column error_text set not null;
alter table public.project_tasks alter column backend set not null;
alter table public.project_tasks alter column protein_sequence set not null;
alter table public.project_tasks alter column ligand_smiles set not null;
alter table public.project_tasks alter column components set not null;
alter table public.project_tasks alter column constraints set not null;
alter table public.project_tasks alter column properties set not null;
alter table public.project_tasks alter column confidence set not null;
alter table public.project_tasks alter column affinity set not null;
alter table public.project_tasks alter column structure_name set not null;
alter table public.project_tasks alter column created_at set not null;
alter table public.project_tasks alter column updated_at set not null;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'projects_user_id_fkey'
      AND conrelid = 'public.projects'::regclass
  ) THEN
    ALTER TABLE public.projects
      ADD CONSTRAINT projects_user_id_fkey
      FOREIGN KEY (user_id)
      REFERENCES public.app_users(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_tasks_project_id_fkey'
      AND conrelid = 'public.project_tasks'::regclass
  ) THEN
    ALTER TABLE public.project_tasks
      ADD CONSTRAINT project_tasks_project_id_fkey
      FOREIGN KEY (project_id)
      REFERENCES public.projects(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

create table if not exists public.project_shares (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null,
  user_id uuid not null,
  granted_by_user_id uuid,
  access_level text not null default 'viewer',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.project_task_shares (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null,
  project_task_id uuid not null,
  user_id uuid not null,
  granted_by_user_id uuid,
  access_level text not null default 'viewer',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.project_shares add column if not exists project_id uuid;
alter table public.project_shares add column if not exists user_id uuid;
alter table public.project_shares add column if not exists granted_by_user_id uuid;
alter table public.project_shares add column if not exists access_level text;
alter table public.project_shares add column if not exists created_at timestamptz;
alter table public.project_shares add column if not exists updated_at timestamptz;

alter table public.project_task_shares add column if not exists project_id uuid;
alter table public.project_task_shares add column if not exists project_task_id uuid;
alter table public.project_task_shares add column if not exists user_id uuid;
alter table public.project_task_shares add column if not exists granted_by_user_id uuid;
alter table public.project_task_shares add column if not exists access_level text;
alter table public.project_task_shares add column if not exists created_at timestamptz;
alter table public.project_task_shares add column if not exists updated_at timestamptz;

delete from public.project_shares where project_id is null or user_id is null;
delete from public.project_task_shares where project_id is null or project_task_id is null or user_id is null;

update public.project_shares set created_at = now() where created_at is null;
update public.project_shares set updated_at = now() where updated_at is null;
update public.project_shares set access_level = 'viewer' where access_level is null or access_level not in ('viewer', 'editor');
update public.project_task_shares set created_at = now() where created_at is null;
update public.project_task_shares set updated_at = now() where updated_at is null;
update public.project_task_shares set access_level = 'viewer' where access_level is null or access_level not in ('viewer', 'editor');

alter table public.project_shares alter column project_id set not null;
alter table public.project_shares alter column user_id set not null;
alter table public.project_shares alter column access_level set not null;
alter table public.project_shares alter column created_at set not null;
alter table public.project_shares alter column updated_at set not null;
alter table public.project_shares alter column access_level set default 'viewer';
alter table public.project_shares alter column created_at set default now();
alter table public.project_shares alter column updated_at set default now();

alter table public.project_task_shares alter column project_id set not null;
alter table public.project_task_shares alter column project_task_id set not null;
alter table public.project_task_shares alter column user_id set not null;
alter table public.project_task_shares alter column access_level set not null;
alter table public.project_task_shares alter column created_at set not null;
alter table public.project_task_shares alter column updated_at set not null;
alter table public.project_task_shares alter column access_level set default 'viewer';
alter table public.project_task_shares alter column created_at set default now();
alter table public.project_task_shares alter column updated_at set default now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_shares_project_id_fkey'
      AND conrelid = 'public.project_shares'::regclass
  ) THEN
    ALTER TABLE public.project_shares
      ADD CONSTRAINT project_shares_project_id_fkey
      FOREIGN KEY (project_id)
      REFERENCES public.projects(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_shares_user_id_fkey'
      AND conrelid = 'public.project_shares'::regclass
  ) THEN
    ALTER TABLE public.project_shares
      ADD CONSTRAINT project_shares_user_id_fkey
      FOREIGN KEY (user_id)
      REFERENCES public.app_users(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_shares_granted_by_user_id_fkey'
      AND conrelid = 'public.project_shares'::regclass
  ) THEN
    ALTER TABLE public.project_shares
      ADD CONSTRAINT project_shares_granted_by_user_id_fkey
      FOREIGN KEY (granted_by_user_id)
      REFERENCES public.app_users(id)
      ON DELETE SET NULL;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_task_shares_project_id_fkey'
      AND conrelid = 'public.project_task_shares'::regclass
  ) THEN
    ALTER TABLE public.project_task_shares
      ADD CONSTRAINT project_task_shares_project_id_fkey
      FOREIGN KEY (project_id)
      REFERENCES public.projects(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_task_shares_project_task_id_fkey'
      AND conrelid = 'public.project_task_shares'::regclass
  ) THEN
    ALTER TABLE public.project_task_shares
      ADD CONSTRAINT project_task_shares_project_task_id_fkey
      FOREIGN KEY (project_task_id)
      REFERENCES public.project_tasks(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_task_shares_user_id_fkey'
      AND conrelid = 'public.project_task_shares'::regclass
  ) THEN
    ALTER TABLE public.project_task_shares
      ADD CONSTRAINT project_task_shares_user_id_fkey
      FOREIGN KEY (user_id)
      REFERENCES public.app_users(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'project_task_shares_granted_by_user_id_fkey'
      AND conrelid = 'public.project_task_shares'::regclass
  ) THEN
    ALTER TABLE public.project_task_shares
      ADD CONSTRAINT project_task_shares_granted_by_user_id_fkey
      FOREIGN KEY (granted_by_user_id)
      REFERENCES public.app_users(id)
      ON DELETE SET NULL;
  END IF;
END
$$;

create unique index if not exists idx_project_shares_project_user on public.project_shares (project_id, user_id);
create index if not exists idx_project_shares_user_id on public.project_shares (user_id, created_at desc);
create index if not exists idx_project_shares_project_id on public.project_shares (project_id, created_at desc);

create unique index if not exists idx_project_task_shares_task_user on public.project_task_shares (project_task_id, user_id);
create index if not exists idx_project_task_shares_user_id on public.project_task_shares (user_id, created_at desc);
create index if not exists idx_project_task_shares_project_id on public.project_task_shares (project_id, created_at desc);

drop table if exists public.project_task_chat_messages cascade;

create table if not exists public.project_copilot_messages (
  id uuid primary key default gen_random_uuid(),
  context_type text not null default 'task_list',
  project_id uuid,
  project_task_id uuid,
  user_id uuid,
  role text not null default 'user',
  content text not null default '',
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.project_copilot_messages add column if not exists context_type text;
alter table public.project_copilot_messages add column if not exists project_id uuid;
alter table public.project_copilot_messages add column if not exists project_task_id uuid;
alter table public.project_copilot_messages add column if not exists user_id uuid;
alter table public.project_copilot_messages add column if not exists role text;
alter table public.project_copilot_messages add column if not exists content text;
alter table public.project_copilot_messages add column if not exists metadata jsonb;
alter table public.project_copilot_messages add column if not exists created_at timestamptz;
alter table public.project_copilot_messages add column if not exists updated_at timestamptz;
update public.project_copilot_messages set context_type = 'task_list' where context_type is null or context_type not in ('project_list', 'task_list', 'task_detail');
update public.project_copilot_messages set role = 'user' where role is null or role not in ('user', 'assistant', 'system');
update public.project_copilot_messages set content = '' where content is null;
update public.project_copilot_messages set metadata = '{}'::jsonb where metadata is null;
update public.project_copilot_messages set created_at = now() where created_at is null;
update public.project_copilot_messages set updated_at = now() where updated_at is null;
alter table public.project_copilot_messages alter column context_type set not null;
alter table public.project_copilot_messages alter column role set not null;
alter table public.project_copilot_messages alter column content set not null;
alter table public.project_copilot_messages alter column metadata set not null;
alter table public.project_copilot_messages alter column created_at set not null;
alter table public.project_copilot_messages alter column updated_at set not null;
alter table public.project_copilot_messages alter column context_type set default 'task_list';
alter table public.project_copilot_messages alter column role set default 'user';
alter table public.project_copilot_messages alter column content set default '';
alter table public.project_copilot_messages alter column metadata set default '{}'::jsonb;
alter table public.project_copilot_messages alter column created_at set default now();
alter table public.project_copilot_messages alter column updated_at set default now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'project_copilot_messages_project_id_fkey'
      AND conrelid = 'public.project_copilot_messages'::regclass
  ) THEN
    ALTER TABLE public.project_copilot_messages
      ADD CONSTRAINT project_copilot_messages_project_id_fkey
      FOREIGN KEY (project_id) REFERENCES public.projects(id) ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'project_copilot_messages_project_task_id_fkey'
      AND conrelid = 'public.project_copilot_messages'::regclass
  ) THEN
    ALTER TABLE public.project_copilot_messages
      ADD CONSTRAINT project_copilot_messages_project_task_id_fkey
      FOREIGN KEY (project_task_id) REFERENCES public.project_tasks(id) ON DELETE CASCADE;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'project_copilot_messages_user_id_fkey'
      AND conrelid = 'public.project_copilot_messages'::regclass
  ) THEN
    ALTER TABLE public.project_copilot_messages
      ADD CONSTRAINT project_copilot_messages_user_id_fkey
      FOREIGN KEY (user_id) REFERENCES public.app_users(id) ON DELETE SET NULL;
  END IF;
END
$$;

create index if not exists idx_project_copilot_messages_scope_time on public.project_copilot_messages (context_type, project_id, project_task_id, created_at asc);
create index if not exists idx_project_copilot_messages_conversation_scope_time
on public.project_copilot_messages ((metadata->>'conversation_scope'), context_type, project_id, project_task_id, created_at desc);

create table if not exists public.project_copilot_states (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null,
  state_key text not null default '',
  data jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.project_copilot_states add column if not exists user_id uuid;
alter table public.project_copilot_states add column if not exists state_key text;
alter table public.project_copilot_states add column if not exists data jsonb;
alter table public.project_copilot_states add column if not exists created_at timestamptz;
alter table public.project_copilot_states add column if not exists updated_at timestamptz;
update public.project_copilot_states set state_key = '' where state_key is null;
update public.project_copilot_states set data = '{}'::jsonb where data is null;
update public.project_copilot_states set created_at = now() where created_at is null;
update public.project_copilot_states set updated_at = now() where updated_at is null;
alter table public.project_copilot_states alter column user_id set not null;
alter table public.project_copilot_states alter column state_key set not null;
alter table public.project_copilot_states alter column data set not null;
alter table public.project_copilot_states alter column created_at set not null;
alter table public.project_copilot_states alter column updated_at set not null;
alter table public.project_copilot_states alter column state_key set default '';
alter table public.project_copilot_states alter column data set default '{}'::jsonb;
alter table public.project_copilot_states alter column created_at set default now();
alter table public.project_copilot_states alter column updated_at set default now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'project_copilot_states_user_id_fkey'
      AND conrelid = 'public.project_copilot_states'::regclass
  ) THEN
    ALTER TABLE public.project_copilot_states
      ADD CONSTRAINT project_copilot_states_user_id_fkey
      FOREIGN KEY (user_id) REFERENCES public.app_users(id) ON DELETE CASCADE;
  END IF;
END
$$;

create unique index if not exists idx_project_copilot_states_user_key_unique on public.project_copilot_states (user_id, state_key);
create index if not exists idx_project_copilot_states_user_key on public.project_copilot_states (user_id, state_key);

create table if not exists public.api_tokens (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null,
  name text not null default '',
  token_hash text not null,
  token_plain text not null default '',
  token_prefix text not null default '',
  token_last4 text not null default '',
  project_id uuid,
  allow_submit boolean not null default true,
  allow_delete boolean not null default false,
  allow_cancel boolean not null default true,
  scopes jsonb not null default '[]'::jsonb,
  is_active boolean not null default true,
  last_used_at timestamptz,
  expires_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.api_tokens add column if not exists user_id uuid;
alter table public.api_tokens add column if not exists name text;
alter table public.api_tokens add column if not exists token_hash text;
alter table public.api_tokens add column if not exists token_plain text;
alter table public.api_tokens add column if not exists token_prefix text;
alter table public.api_tokens add column if not exists token_last4 text;
alter table public.api_tokens add column if not exists project_id uuid;
alter table public.api_tokens add column if not exists allow_submit boolean;
alter table public.api_tokens add column if not exists allow_delete boolean;
alter table public.api_tokens add column if not exists allow_cancel boolean;
alter table public.api_tokens add column if not exists scopes jsonb;
alter table public.api_tokens add column if not exists is_active boolean;
alter table public.api_tokens add column if not exists last_used_at timestamptz;
alter table public.api_tokens add column if not exists expires_at timestamptz;
alter table public.api_tokens add column if not exists revoked_at timestamptz;
alter table public.api_tokens add column if not exists created_at timestamptz;
alter table public.api_tokens add column if not exists updated_at timestamptz;

update public.api_tokens set name = 'Token' where name is null or name = '';
update public.api_tokens set token_hash = encode(gen_random_bytes(32), 'hex') where token_hash is null or token_hash = '';
update public.api_tokens set token_plain = '' where token_plain is null;
update public.api_tokens set token_prefix = substring(token_hash from 1 for 12) where token_prefix is null or token_prefix = '';
update public.api_tokens set token_last4 = right(token_hash, 4) where token_last4 is null or token_last4 = '';
update public.api_tokens set allow_submit = true where allow_submit is null;
update public.api_tokens set allow_delete = false where allow_delete is null;
update public.api_tokens set allow_cancel = true where allow_cancel is null;
update public.api_tokens set scopes = '[]'::jsonb where scopes is null;
update public.api_tokens set is_active = true where is_active is null;
update public.api_tokens set created_at = now() where created_at is null;
update public.api_tokens set updated_at = now() where updated_at is null;
delete from public.api_tokens where user_id is null;

alter table public.api_tokens alter column user_id set not null;
alter table public.api_tokens alter column name set not null;
alter table public.api_tokens alter column token_hash set not null;
alter table public.api_tokens alter column token_plain set not null;
alter table public.api_tokens alter column token_prefix set not null;
alter table public.api_tokens alter column token_last4 set not null;
alter table public.api_tokens alter column allow_submit set not null;
alter table public.api_tokens alter column allow_delete set not null;
alter table public.api_tokens alter column allow_cancel set not null;
alter table public.api_tokens alter column scopes set not null;
alter table public.api_tokens alter column is_active set not null;
alter table public.api_tokens alter column created_at set not null;
alter table public.api_tokens alter column updated_at set not null;
alter table public.api_tokens alter column name set default '';
alter table public.api_tokens alter column token_plain set default '';
alter table public.api_tokens alter column token_prefix set default '';
alter table public.api_tokens alter column token_last4 set default '';
alter table public.api_tokens alter column allow_submit set default true;
alter table public.api_tokens alter column allow_delete set default false;
alter table public.api_tokens alter column allow_cancel set default true;
alter table public.api_tokens alter column scopes set default '[]'::jsonb;
alter table public.api_tokens alter column is_active set default true;
alter table public.api_tokens alter column created_at set default now();
alter table public.api_tokens alter column updated_at set default now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'api_tokens_project_id_fkey'
      AND conrelid = 'public.api_tokens'::regclass
  ) THEN
    ALTER TABLE public.api_tokens
      ADD CONSTRAINT api_tokens_project_id_fkey
      FOREIGN KEY (project_id)
      REFERENCES public.projects(id)
      ON DELETE SET NULL;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'api_tokens_user_id_fkey'
      AND conrelid = 'public.api_tokens'::regclass
  ) THEN
    ALTER TABLE public.api_tokens
      ADD CONSTRAINT api_tokens_user_id_fkey
      FOREIGN KEY (user_id)
      REFERENCES public.app_users(id)
      ON DELETE CASCADE;
  END IF;
END
$$;

create unique index if not exists idx_api_tokens_token_hash on public.api_tokens (token_hash);
create index if not exists idx_api_tokens_user_id on public.api_tokens (user_id, created_at desc);
create index if not exists idx_api_tokens_active on public.api_tokens (is_active, created_at desc);
create index if not exists idx_api_tokens_project_id on public.api_tokens (project_id, created_at desc);

create table if not exists public.api_token_usage (
  id uuid primary key default gen_random_uuid(),
  token_id uuid,
  user_id uuid,
  method text not null default '',
  path text not null default '',
  action text not null default '',
  status_code integer not null default 0,
  succeeded boolean not null default false,
  duration_ms integer,
  client text not null default '',
  meta jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

alter table public.api_token_usage add column if not exists token_id uuid;
alter table public.api_token_usage add column if not exists user_id uuid;
alter table public.api_token_usage add column if not exists method text;
alter table public.api_token_usage add column if not exists path text;
alter table public.api_token_usage add column if not exists action text;
alter table public.api_token_usage add column if not exists status_code integer;
alter table public.api_token_usage add column if not exists succeeded boolean;
alter table public.api_token_usage add column if not exists duration_ms integer;
alter table public.api_token_usage add column if not exists client text;
alter table public.api_token_usage add column if not exists meta jsonb;
alter table public.api_token_usage add column if not exists created_at timestamptz;

update public.api_token_usage set method = '' where method is null;
update public.api_token_usage set path = '' where path is null;
update public.api_token_usage set action = '' where action is null;
update public.api_token_usage set status_code = 0 where status_code is null;
update public.api_token_usage set succeeded = false where succeeded is null;
update public.api_token_usage set client = '' where client is null;
update public.api_token_usage set meta = '{}'::jsonb where meta is null;
update public.api_token_usage set created_at = now() where created_at is null;

alter table public.api_token_usage alter column method set not null;
alter table public.api_token_usage alter column path set not null;
alter table public.api_token_usage alter column action set not null;
alter table public.api_token_usage alter column status_code set not null;
alter table public.api_token_usage alter column succeeded set not null;
alter table public.api_token_usage alter column client set not null;
alter table public.api_token_usage alter column meta set not null;
alter table public.api_token_usage alter column created_at set not null;
alter table public.api_token_usage alter column method set default '';
alter table public.api_token_usage alter column path set default '';
alter table public.api_token_usage alter column action set default '';
alter table public.api_token_usage alter column status_code set default 0;
alter table public.api_token_usage alter column succeeded set default false;
alter table public.api_token_usage alter column client set default '';
alter table public.api_token_usage alter column meta set default '{}'::jsonb;
alter table public.api_token_usage alter column created_at set default now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'api_token_usage_token_id_fkey'
      AND conrelid = 'public.api_token_usage'::regclass
  ) THEN
    ALTER TABLE public.api_token_usage
      ADD CONSTRAINT api_token_usage_token_id_fkey
      FOREIGN KEY (token_id)
      REFERENCES public.api_tokens(id)
      ON DELETE SET NULL;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'api_token_usage_user_id_fkey'
      AND conrelid = 'public.api_token_usage'::regclass
  ) THEN
    ALTER TABLE public.api_token_usage
      ADD CONSTRAINT api_token_usage_user_id_fkey
      FOREIGN KEY (user_id)
      REFERENCES public.app_users(id)
      ON DELETE SET NULL;
  END IF;
END
$$;

create index if not exists idx_api_token_usage_token_id_created_at on public.api_token_usage (token_id, created_at desc);
create index if not exists idx_api_token_usage_created_at on public.api_token_usage (created_at desc);

create index if not exists idx_projects_user_id on public.projects (user_id);
create index if not exists idx_projects_updated_at on public.projects (updated_at desc);
create index if not exists idx_projects_deleted_at on public.projects (deleted_at);
create index if not exists idx_project_tasks_project_id on public.project_tasks (project_id, created_at desc);
create index if not exists idx_project_tasks_project_state on public.project_tasks (project_id, task_state);
create index if not exists idx_project_tasks_task_id on public.project_tasks (task_id);
-- 运行时任务 id 的唯一部分索引: gateway 快照插入与 UI DRAFT 行挂接 task_id 都依赖它去重
create unique index if not exists uniq_project_tasks_task_id on public.project_tasks (task_id) where task_id <> '';

create or replace function public.strip_task_components_for_storage(input jsonb)
returns jsonb
language sql
immutable
as $$
  select
    case
      when jsonb_typeof(input) = 'array' then (
        select coalesce(
          jsonb_agg(
            case
              when jsonb_typeof(compact_snake.elem->'templateUpload') = 'object'
                then jsonb_set(
                  compact_snake.elem,
                  '{templateUpload}',
                  (compact_snake.elem->'templateUpload') - 'content',
                  true
                )
              else compact_snake.elem
            end
          ),
          '[]'::jsonb
        )
        from (
          select
            case
              when jsonb_typeof(elem->'template_upload') = 'object'
                then jsonb_set(elem, '{template_upload}', (elem->'template_upload') - 'content', true)
              else elem
            end as elem
          from jsonb_array_elements(input) as elem
        ) as compact_snake
      )
      else '[]'::jsonb
    end;
$$;

-- Keep task snapshot metadata, strip bulky template text, keep affinity upload content for Components recovery.
update public.project_tasks
set components = public.strip_task_components_for_storage(components)
where public.strip_task_components_for_storage(components) is distinct from components;

create or replace function public.strip_task_components_for_list(input jsonb)
returns jsonb
language sql
immutable
as $$
  select
    case
      when jsonb_typeof(input) = 'array' then (
        select coalesce(
          jsonb_agg(
            (
              case
                when coalesce(elem->>'id', '') in ('__affinity_target_upload__', '__affinity_ligand_upload__')
                  or jsonb_typeof(elem->'affinityUpload') = 'object'
                  or jsonb_typeof(elem->'affinity_upload') = 'object'
                  then jsonb_set(elem, '{sequence}', to_jsonb(''::text), true)
                else elem
              end
            ) - 'templateUpload' - 'template_upload' - 'affinityUpload' - 'affinity_upload'
          ),
          '[]'::jsonb
        )
        from jsonb_array_elements(input) as elem
      )
      else '[]'::jsonb
    end;
$$;

create or replace function public.project_tasks_compact_components_for_storage()
returns trigger as $$
begin
  NEW.components = public.strip_task_components_for_storage(NEW.components);
  return NEW;
end;
$$ language plpgsql;

drop view if exists public.project_tasks_list;
create or replace view public.project_tasks_list as
select
  id,
  project_id,
  name,
  summary,
  task_id,
  task_state,
  status_text,
  error_text,
  backend,
  seed,
  protein_sequence,
  ligand_smiles,
  public.strip_task_components_for_list(components) as components,
  properties,
  confidence,
  structure_name,
  submitted_at,
  completed_at,
  duration_seconds,
  created_at,
  updated_at,
  affinity
from public.project_tasks;
-- 视图默认以所有者身份读取底层表，会绕过行级安全；改为以调用者身份执行。
alter view public.project_tasks_list set (security_invoker = true);

drop view if exists public.project_task_counts;
create or replace view public.project_task_counts as
with normalized as (
  select
    project_id,
    upper(coalesce(task_state, '')) as normalized_task_state,
    greatest(
      0,
      coalesce(
        nullif(properties->'lead_opt_state'->'prediction_summary'->>'total', '')::bigint,
        nullif(properties->'lead_opt_list'->'prediction_summary'->>'total', '')::bigint,
        0
      )
    ) as lead_opt_total,
    greatest(
      0,
      coalesce(
        nullif(properties->'lead_opt_state'->'prediction_summary'->>'running', '')::bigint,
        nullif(properties->'lead_opt_list'->'prediction_summary'->>'running', '')::bigint,
        0
      )
    ) as lead_opt_running,
    greatest(
      0,
      coalesce(
        nullif(properties->'lead_opt_state'->'prediction_summary'->>'queued', '')::bigint,
        nullif(properties->'lead_opt_list'->'prediction_summary'->>'queued', '')::bigint,
        0
      )
    ) as lead_opt_queued,
    greatest(
      0,
      coalesce(
        nullif(properties->'lead_opt_state'->'prediction_summary'->>'success', '')::bigint,
        nullif(properties->'lead_opt_list'->'prediction_summary'->>'success', '')::bigint,
        0
      )
    ) as lead_opt_success,
    greatest(
      0,
      coalesce(
        nullif(properties->'lead_opt_state'->'prediction_summary'->>'failure', '')::bigint,
        nullif(properties->'lead_opt_list'->'prediction_summary'->>'failure', '')::bigint,
        0
      )
    ) as lead_opt_failure
  from public.project_tasks
)
select
  project_id,
  sum(
    case
      when lead_opt_total > 0 then lead_opt_total
      else 1
    end
  )::bigint as total_count,
  sum(
    case
      when lead_opt_total > 0 then least(
        lead_opt_running,
        greatest(lead_opt_total - lead_opt_success - lead_opt_failure, 0)
      )
      else 0
    end
  )::bigint as running_count,
  sum(
    case
      when lead_opt_total > 0 then lead_opt_success
      when normalized_task_state = 'SUCCESS' then 1
      else 0
    end
  )::bigint as success_count,
  sum(
    case
      when lead_opt_total > 0 then lead_opt_failure
      when normalized_task_state = 'FAILURE' then 1
      else 0
    end
  )::bigint as failure_count,
  sum(
    case
      when lead_opt_total > 0 then least(
        lead_opt_queued,
        greatest(
          lead_opt_total
          - lead_opt_success
          - lead_opt_failure
          - least(lead_opt_running, greatest(lead_opt_total - lead_opt_success - lead_opt_failure, 0)),
          0
        )
      )
      when normalized_task_state in ('QUEUED', 'RUNNING') then 1
      else 0
    end
  )::bigint as queued_count,
  sum(
    case
      when lead_opt_total > 0 then greatest(
        lead_opt_total
        - lead_opt_success
        - lead_opt_failure
        - least(lead_opt_running, greatest(lead_opt_total - lead_opt_success - lead_opt_failure, 0))
        - least(
          lead_opt_queued,
          greatest(
            lead_opt_total
            - lead_opt_success
            - lead_opt_failure
            - least(lead_opt_running, greatest(lead_opt_total - lead_opt_success - lead_opt_failure, 0)),
            0
          )
        ),
        0
      )
      when normalized_task_state not in ('SUCCESS', 'FAILURE', 'QUEUED', 'RUNNING') then 1
      else 0
    end
  )::bigint as other_count
from normalized
group by project_id;
alter view public.project_task_counts set (security_invoker = true);

drop view if exists public.project_lead_opt_child_tasks;
create or replace view public.project_lead_opt_child_tasks as
with lead_opt_sources as (
  select
    id as project_task_id,
    project_id,
    coalesce(
      nullif(properties->'lead_opt_state'->'prediction_by_smiles', '{}'::jsonb),
      nullif(properties->'lead_opt_list'->'prediction_by_smiles', '{}'::jsonb),
      nullif(confidence->'lead_opt_mmp'->'prediction_by_smiles', '{}'::jsonb),
      '{}'::jsonb
    ) as prediction_by_smiles
  from public.project_tasks
)
select
  source.project_task_id,
  source.project_id,
  entry.key as prediction_key,
  coalesce(entry.value->>'taskId', entry.value->>'task_id') as child_task_id,
  upper(coalesce(entry.value->>'state', '')) as child_task_state
from lead_opt_sources as source
cross join lateral jsonb_each(source.prediction_by_smiles) as entry(key, value)
where coalesce(entry.value->>'taskId', entry.value->>'task_id', '') <> '';
alter view public.project_lead_opt_child_tasks set (security_invoker = true);

create or replace function public.set_updated_at()
returns trigger as $$
begin
  NEW.updated_at = now();
  return NEW;
end;
$$ language plpgsql;

drop trigger if exists trg_app_users_updated_at on public.app_users;
create trigger trg_app_users_updated_at
before update on public.app_users
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_projects_updated_at on public.projects;
create trigger trg_projects_updated_at
before update on public.projects
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_project_tasks_updated_at on public.project_tasks;
create trigger trg_project_tasks_updated_at
before update on public.project_tasks
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_project_shares_updated_at on public.project_shares;
create trigger trg_project_shares_updated_at
before update on public.project_shares
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_project_task_shares_updated_at on public.project_task_shares;
create trigger trg_project_task_shares_updated_at
before update on public.project_task_shares
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_project_copilot_messages_updated_at on public.project_copilot_messages;
create trigger trg_project_copilot_messages_updated_at
before update on public.project_copilot_messages
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_api_tokens_updated_at on public.api_tokens;
create trigger trg_api_tokens_updated_at
before update on public.api_tokens
for each row
execute procedure public.set_updated_at();

drop trigger if exists trg_project_tasks_compact_components on public.project_tasks;
create trigger trg_project_tasks_compact_components
before insert or update of components on public.project_tasks
for each row
execute procedure public.project_tasks_compact_components_for_storage();

drop trigger if exists trg_project_copilot_states_updated_at on public.project_copilot_states;
create trigger trg_project_copilot_states_updated_at
before update on public.project_copilot_states
for each row
execute procedure public.set_updated_at();

alter table public.app_users enable row level security;
alter table public.projects enable row level security;
alter table public.project_tasks enable row level security;
alter table public.project_shares enable row level security;
alter table public.project_task_shares enable row level security;
alter table public.project_copilot_messages enable row level security;
alter table public.project_copilot_states enable row level security;
alter table public.api_tokens enable row level security;
alter table public.api_token_usage enable row level security;

create policy app_users_service_all
on public.app_users
for all
to service_role
using (true)
with check (true);

-- F2: api_tokens is service-role only (the management API mints/lists/revokes tokens);
-- the browser never touches token rows.
create policy api_tokens_service_all
on public.api_tokens
for all
to service_role
using (true)
with check (true);

drop view if exists public.api_token_usage_daily;
create or replace view public.api_token_usage_daily as
select
  token_id,
  date_trunc('day', created_at)::date as usage_day,
  count(*)::bigint as total_count,
  count(*) filter (where succeeded)::bigint as success_count,
  count(*) filter (where not succeeded)::bigint as error_count
from public.api_token_usage
group by token_id, date_trunc('day', created_at)::date;
alter view public.api_token_usage_daily set (security_invoker = true);

-- ── 登录用户的行级安全 ────────────────────────────────────────────────────────────────────
-- 浏览器经网关访问项目数据：网关校验会话后签发带 user_id 的短令牌，请求以 authenticated
-- 角色到达 PostgREST，由下面的策略限定每个用户可见与可写的行。匿名角色不持有数据权限。

create or replace function public.vbio_user_id() returns uuid
language sql stable as $$
  select (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'user_id')::uuid
$$;

create or replace function public.vbio_owned_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select p.id
  from public.projects p
  where p.deleted_at is null and p.user_id = vbio_user_id()
$$;

create or replace function public.vbio_shared_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_owned_project_ids()
  union
  select s.project_id
  from public.project_shares s
  join public.projects p on p.id = s.project_id and p.deleted_at is null
  where s.user_id = vbio_user_id()
$$;

create or replace function public.vbio_writable_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_owned_project_ids()
  union
  select s.project_id
  from public.project_shares s
  join public.projects p on p.id = s.project_id and p.deleted_at is null
  where s.user_id = vbio_user_id() and s.access_level = 'editor'
$$;

-- 单个任务的分享让接收者读到所在项目，页头依赖这一行，但不放开项目下的其他任务。
create or replace function public.vbio_readable_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_shared_project_ids()
  union
  select t.project_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id()
$$;

create or replace function public.vbio_shared_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select ts.project_task_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id()
$$;

create or replace function public.vbio_writable_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select t.id
  from public.project_tasks t
  where t.project_id in (select vbio_writable_project_ids())
  union
  select ts.project_task_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id() and ts.access_level = 'editor'
$$;

create or replace function public.vbio_owned_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select t.id
  from public.project_tasks t
  where t.project_id in (select vbio_owned_project_ids())
$$;

create or replace function public.vbio_owned_token_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select tk.id
  from public.api_tokens tk
  where tk.user_id = vbio_user_id()
$$;

-- ── 归属列 ──────────────────────────────────────────────────────────────────────────────
-- 所有者与所属项目由创建时的策略决定，浏览器之后不能改写。
create or replace function public.reject_browser_change() returns trigger
language plpgsql as $$
begin
  raise exception '%', tg_argv[0];
end
$$;

create trigger trg_projects_keep_owner
before update of user_id on public.projects
for each row
when (new.user_id is distinct from old.user_id and current_user = 'authenticated')
execute function public.reject_browser_change('project owner cannot be changed');

create trigger trg_project_tasks_keep_project
before update of project_id on public.project_tasks
for each row
when (new.project_id is distinct from old.project_id and current_user = 'authenticated')
execute function public.reject_browser_change('task cannot move to another project');

-- ── app_users ───────────────────────────────────────────────────────────────────────────
-- 登录用户只读展示列；已停用的账号不出现在分享对象的选择列表里。
create policy app_users_authenticated_display
on public.app_users
for select
to authenticated
using (deleted_at is null);

-- ── projects ────────────────────────────────────────────────────────────────────────────
-- 读取策略会对写入后返回的行再检查一遍，而集合在语句开始时已经算好，新行不在其中；
-- 所以先按行判断所有者（软删除的项目不再可见），再落到可读项目。
create policy projects_authenticated_select
on public.projects
for select
to authenticated
using ((user_id = vbio_user_id() and deleted_at is null) or id in (select vbio_readable_project_ids()));

create policy projects_authenticated_insert
on public.projects
for insert
to authenticated
with check (user_id = vbio_user_id());

create policy projects_authenticated_update
on public.projects
for update
to authenticated
using (id in (select vbio_writable_project_ids()))
with check (id in (select vbio_writable_project_ids()));

-- ── project_tasks ───────────────────────────────────────────────────────────────────────
-- 任务级分享只覆盖被分享的那一行：编辑者可改可删该行，但不能在项目里新建任务。
create policy project_tasks_authenticated_select
on public.project_tasks
for select
to authenticated
using (project_id in (select vbio_shared_project_ids()) or id in (select vbio_shared_task_ids()));

create policy project_tasks_authenticated_insert
on public.project_tasks
for insert
to authenticated
with check (project_id in (select vbio_writable_project_ids()));

create policy project_tasks_authenticated_update
on public.project_tasks
for update
to authenticated
using (id in (select vbio_writable_task_ids()))
with check (id in (select vbio_writable_task_ids()));

create policy project_tasks_authenticated_delete
on public.project_tasks
for delete
to authenticated
using (id in (select vbio_writable_task_ids()));

-- ── project_shares / project_task_shares ────────────────────────────────────────────────
-- 所有者管理自己项目上的分享，其他用户只读到发给自己的记录。
create policy project_shares_authenticated_select
on public.project_shares
for select
to authenticated
using (user_id = vbio_user_id() or project_id in (select vbio_owned_project_ids()));

create policy project_shares_authenticated_insert
on public.project_shares
for insert
to authenticated
with check (project_id in (select vbio_owned_project_ids()));

create policy project_shares_authenticated_update
on public.project_shares
for update
to authenticated
using (project_id in (select vbio_owned_project_ids()))
with check (project_id in (select vbio_owned_project_ids()));

create policy project_shares_authenticated_delete
on public.project_shares
for delete
to authenticated
using (project_id in (select vbio_owned_project_ids()));

create policy project_task_shares_authenticated_select
on public.project_task_shares
for select
to authenticated
using (user_id = vbio_user_id() or project_id in (select vbio_owned_project_ids()));

create policy project_task_shares_authenticated_insert
on public.project_task_shares
for insert
to authenticated
with check (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

create policy project_task_shares_authenticated_update
on public.project_task_shares
for update
to authenticated
using (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
)
with check (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

create policy project_task_shares_authenticated_delete
on public.project_task_shares
for delete
to authenticated
using (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

-- ── project_copilot_messages / project_copilot_states ───────────────────────────────────
-- 对话按用户隔离。助手消息的 user_id 为空，以 metadata.owner_user_id 归属；
-- 插入时归属必须是本人，否则可以往别人的对话里写消息。
create policy project_copilot_messages_authenticated_select
on public.project_copilot_messages
for select
to authenticated
using (user_id = vbio_user_id() or metadata ->> 'owner_user_id' = vbio_user_id()::text);

create policy project_copilot_messages_authenticated_insert
on public.project_copilot_messages
for insert
to authenticated
with check (
  (user_id = vbio_user_id() or user_id is null)
  and coalesce(metadata ->> 'owner_user_id', vbio_user_id()::text) = vbio_user_id()::text
);

create policy project_copilot_messages_authenticated_delete
on public.project_copilot_messages
for delete
to authenticated
using (user_id = vbio_user_id() or (user_id is null and metadata ->> 'owner_user_id' = vbio_user_id()::text));

create policy project_copilot_states_authenticated_select
on public.project_copilot_states
for select
to authenticated
using (user_id = vbio_user_id());

create policy project_copilot_states_authenticated_insert
on public.project_copilot_states
for insert
to authenticated
with check (user_id = vbio_user_id());

create policy project_copilot_states_authenticated_update
on public.project_copilot_states
for update
to authenticated
using (user_id = vbio_user_id())
with check (user_id = vbio_user_id());

create policy project_copilot_states_authenticated_delete
on public.project_copilot_states
for delete
to authenticated
using (user_id = vbio_user_id());

-- ── api_token_usage ─────────────────────────────────────────────────────────────────────
-- 用量记录按令牌归属；api_token_usage_daily 经 security_invoker 沿用这一条。
create policy api_token_usage_authenticated_select
on public.api_token_usage
for select
to authenticated
using (token_id in (select vbio_owned_token_ids()));

-- ── 授权 ────────────────────────────────────────────────────────────────────────────────
-- 服务角色读写全部行；登录用户只拿到界面用到的命令；匿名角色无。
grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.app_users to service_role;
grant select, insert, update, delete on public.projects to service_role;
grant select, insert, update, delete on public.project_tasks to service_role;
grant select, insert, update, delete on public.project_shares to service_role;
grant select, insert, update, delete on public.project_task_shares to service_role;
grant select, insert, update, delete on public.project_copilot_messages to service_role;
grant select, insert, update, delete on public.project_copilot_states to service_role;
grant select, insert, update, delete on public.api_tokens to service_role;
grant select, insert, update, delete on public.api_token_usage to service_role;
grant select on public.project_tasks_list to authenticated, service_role;
grant select on public.project_task_counts to authenticated, service_role;
grant select on public.project_lead_opt_child_tasks to authenticated, service_role;
grant select on public.api_token_usage_daily to authenticated, service_role;
grant select (id, username, name, avatar_url, created_at, last_login_at) on public.app_users to authenticated;
grant select, insert, update on public.projects to authenticated;
grant select, insert, update, delete on public.project_tasks to authenticated;
grant select, insert, update, delete on public.project_shares to authenticated;
grant select, insert, update, delete on public.project_task_shares to authenticated;
grant select, insert, delete on public.project_copilot_messages to authenticated;
grant select, insert, update, delete on public.project_copilot_states to authenticated;
grant select on public.api_token_usage to authenticated;
