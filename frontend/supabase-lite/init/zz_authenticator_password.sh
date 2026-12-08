psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set pw="$POSTGRES_AUTHENTICATOR_PASSWORD" <<'SQL'
alter role authenticator password :'pw';
SQL
