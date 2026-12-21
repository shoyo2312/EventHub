FROM postgres:18
# ca-certificates is only a recommendation of pgbackrest: without it, no TLS to R2 can be verified.
RUN apt-get update && apt-get install -y --no-install-recommends pgbackrest ca-certificates && apt-get clean
COPY pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
