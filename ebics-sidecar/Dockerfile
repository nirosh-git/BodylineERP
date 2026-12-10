# OSS-EBICS-Sidecar: PHP-Engine ebics-api/ebics-client-php hinter dünnem REST-Layer.
FROM php:8.3-cli

# Systembibliotheken + PHP-Extensions, die ebics-client-php braucht
# (gmp/bcmath für RSA-Mathematik, zip für FUL/FDL, xml ist im Core).
RUN apt-get update && apt-get install -y --no-install-recommends \
        git unzip libgmp-dev libzip-dev \
    && docker-php-ext-install gmp bcmath zip \
    && rm -rf /var/lib/apt/lists/*

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

WORKDIR /app
COPY composer.json /app/composer.json
RUN composer install --no-interaction --no-progress --prefer-dist --no-dev \
    || composer update --no-interaction --no-progress --prefer-dist --no-dev

COPY public /app/public
RUN mkdir -p /app/keyrings && chmod 700 /app/keyrings

EXPOSE 8077
# Eingebauter PHP-Server; index.php agiert als Front-Controller/Router.
CMD ["php", "-S", "0.0.0.0:8077", "/app/public/index.php"]
