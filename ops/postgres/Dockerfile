FROM postgres:18
RUN apt-get update && apt-get install -y --no-install-recommends pgbackrest && apt-get clean
COPY pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
