do $$
declare
    entry record;
begin
    for entry in
        select schemaname, tablename, policyname
        from pg_policies
        where schemaname = 'public' and 'anon' = any(roles)
    loop
        execute format('drop policy %I on %I.%I', entry.policyname, entry.schemaname, entry.tablename);
    end loop;

    for entry in
        select relation.relname, attribute.attname
        from pg_attribute attribute
        join pg_class relation on relation.oid = attribute.attrelid
        join pg_namespace namespace on namespace.oid = relation.relnamespace
        where namespace.nspname = 'public'
          and exists (
              select 1
              from aclexplode(attribute.attacl) privilege
              where privilege.grantee = (select oid from pg_roles where rolname = 'anon')
          )
    loop
        execute format('revoke all (%I) on %I from anon', entry.attname, entry.relname);
    end loop;
end $$;

revoke all on all tables in schema public from anon;
revoke all on all sequences in schema public from anon;
revoke all on all functions in schema public from anon;
revoke usage on schema public from anon;
drop role if exists anon;
