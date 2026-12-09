# Connect JARVIS to the CRM, read-only

JARVIS reads the H&P CRM (Supabase tables `leads` and `notes`). It signs in as its own user,
and **the database itself refuses that user's writes**. JARVIS's code never writes either, but
the code isn't the only safeguard. If JARVIS ever reads a dodgy email, the database still
won't let it change client data.

Do all of this in the Supabase dashboard for the CRM project. Takes about 10 minutes.

---

## Step 1: Close the sign-up door (do this first)

Right now the CRM's rules say *"any logged-in user can do anything"*. The anon key is
public by design: it ships inside the CRM's web page. So if public sign-ups are switched on, a
stranger can create an account and edit or delete every lead.

1. **Authentication → Sign In / Providers** (older dashboards: *Authentication → Providers → Email*).
2. Turn **off** "Allow new users to sign up". Save.
3. From now on, add callers yourself under **Authentication → Users → Add user**.

## Step 2: Create the JARVIS user

1. **Authentication → Users → Add user → Create new user.**
2. Email: any address you control, e.g. `jarvis@<your-domain>`. It never receives mail.
3. Password: long and random. Save it in your password manager.
4. Tick **Auto Confirm User**. Create.

## Step 3: Make it read-only in the database

**SQL Editor → New query**, paste the block below, change the email on the marked line, then **Run**.

```sql
-- 1) Flag the JARVIS login as read-only. app_metadata can only be changed from the
--    dashboard or SQL, never by the user itself, so JARVIS cannot un-flag itself.
update auth.users
set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb) || '{"read_only": true}'::jsonb
where email = 'jarvis@your-domain.com';          -- <<< CHANGE THIS

-- 2) True for every login except read-only ones.
create or replace function public.can_write()
returns boolean
language sql
stable
as $$
  select coalesce((auth.jwt() -> 'app_metadata' ->> 'read_only')::boolean, false) = false
$$;

-- 3) Replace "any logged-in user can do anything" with read for all, write for writers.
drop policy if exists "Authenticated users can manage leads" on public.leads;
drop policy if exists "Authenticated users can manage notes" on public.notes;

create policy "leads: read"   on public.leads for select to authenticated using (true);
create policy "leads: insert" on public.leads for insert to authenticated with check (public.can_write());
create policy "leads: update" on public.leads for update to authenticated using (public.can_write()) with check (public.can_write());
create policy "leads: delete" on public.leads for delete to authenticated using (public.can_write());

create policy "notes: read"   on public.notes for select to authenticated using (true);
create policy "notes: insert" on public.notes for insert to authenticated with check (public.can_write());
create policy "notes: update" on public.notes for update to authenticated using (public.can_write()) with check (public.can_write());
create policy "notes: delete" on public.notes for delete to authenticated using (public.can_write());
```

**Check it took.** Run these two queries:

```sql
select email, raw_app_meta_data ->> 'read_only' as read_only
from auth.users where email = 'jarvis@your-domain.com';   -- expect: true

select tablename, policyname, cmd from pg_policies
where schemaname = 'public' order by tablename, cmd;       -- expect: 8 rows, nothing else
```

If the second query shows any **other** policy on `leads` or `notes`, tell Claude before you
continue. Postgres combines policies with OR, so one leftover "allow all" rule would undo all of this.

## Step 4: Prove it with your own eyes

1. Open the CRM web app and sign in **as the JARVIS user**.
2. Open any lead, change one letter of its name, and save. **It must fail.** The lead
   should be unchanged after a refresh.
   - Watch out for an update that "succeeds" but changes nothing. That is Postgres quietly
     filtering the row out, and it still means the block worked. Refresh to confirm.
3. Sign out, sign in as **yourself**, and make a real edit. It must still work.

## Step 5: Keys into `.env` on your laptop (never into a chat)

Open `Documents\jarvis\.env` in Notepad and fill in:

| `.env` line | Where to find it in Supabase |
|---|---|
| `SUPABASE_URL=` | Project Settings → Data API (or API) → **Project URL** |
| `SUPABASE_ANON_KEY=` | Project Settings → API Keys → **anon / public** key (a newer `sb_publishable_…` key also works) |
| `SUPABASE_EMAIL=` | the JARVIS user's email from Step 2 |
| `SUPABASE_PASSWORD=` | the JARVIS user's password from Step 2 |

**Never** use the `service_role` / `sb_secret_…` key. It ignores every rule above.

## Step 6: Test from JARVIS

PowerShell, in `Documents\jarvis`:

```powershell
$env:JARVIS_DEMO="0"; py agent\data.py crm-test
```

Expected: `[live] CRM: <n> leads, <n> call notes · new …, hot …`.
An error starting with `✗` tells you which line of `.env` is wrong.
