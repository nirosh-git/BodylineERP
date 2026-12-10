<?php
/**
 * OSS-EBICS-Sidecar für Bodyline ERP — Front-Controller (REST um ebics-api/ebics-client-php, MIT).
 * Portiert aus erp-techprax/ebics-sidecar. Ohne Zahlungs-Upload (BTU/pain.001): Bodyline holt nur
 * Kontoauszüge ab und kann über diesen Dienst keine Zahlungen auslösen.
 *
 * Lauscht nur lokal (Docker bindet 127.0.0.1) — nie öffentlich.
 * Bodyline ERP (app/services/bankkanal/ebics.py) ruft diese Endpunkte; EBICS-Schlüssel liegen pro
 * Verbindung als Keyring-JSON im Volume /app/keyrings (root-only).
 *
 * Endpunkte:
 *   GET  /health                      Engine-/Extension-Status
 *   POST /keyring/create              3 Schlüssel erzeugen + Keyring speichern   (offline)
 *   POST /keyring/info                Status/Existenz eines Keyrings             (offline)
 *   POST /bank-letter                 INI-Brief (txt|html|pdf)                   (offline)
 *   POST /ini                         A005 an die Bank senden                    (Bank nötig)
 *   POST /hia                         X002+E002 an die Bank senden               (Bank nötig)
 *   POST /hpb                         Bank-Schlüssel abholen                     (Bank nötig)
 *   POST /download                    BTD (z.B. camt.053/054)                    (Bank nötig)
 *   POST /hac                         Kundenprotokoll (pain.002) abholen         (Bank nötig)
 *   POST /haa                         freigeschaltete Auftragsarten (BTF)        (Bank nötig)
 */
declare(strict_types=1);

use EbicsApi\Ebics\Services\FileKeyringManager;
use EbicsApi\Ebics\Models\Bank;
use EbicsApi\Ebics\Models\User;
use EbicsApi\Ebics\EbicsClient;
use EbicsApi\Ebics\Models\X509\BankX509Generator;
use EbicsApi\Ebics\Orders\INI;
use EbicsApi\Ebics\Orders\HIA;
use EbicsApi\Ebics\Orders\HPB;
use EbicsApi\Ebics\Orders\BTD;
use EbicsApi\Ebics\Orders\HAC;
use EbicsApi\Ebics\Orders\HAA;
use EbicsApi\Ebics\Contexts\BTDContext;
use EbicsApi\Ebics\Contracts\EbicsResponseExceptionInterface;

header('Content-Type: application/json; charset=utf-8');

require '/app/vendor/autoload.php';

const KEYRING_DIR = '/app/keyrings';

// ── kleine Helfer ─────────────────────────────────────────────────────────────
function body(): array
{
    $raw = file_get_contents('php://input') ?: '';
    $data = json_decode($raw, true);
    return is_array($data) ? $data : [];
}

function need(array $in, string $key): string
{
    $v = trim((string) ($in[$key] ?? ''));
    if ($v === '') {
        throw new RuntimeException("Pflichtfeld fehlt: $key");
    }
    return $v;
}

function keyring_path(array $in): string
{
    $cid = preg_replace('/[^A-Za-z0-9_-]/', '', (string) ($in['connection_id'] ?? ''));
    if ($cid === '') {
        throw new RuntimeException('connection_id fehlt/ungültig');
    }
    return KEYRING_DIR . '/' . $cid . '.json';
}

function ebics_version(array $in): string
{
    // Bodyline übergibt 'VERSION_30' (Default, Schweizer Banken)
    $v = (string) ($in['version'] ?? 'VERSION_30');
    return in_array($v, ['VERSION_24', 'VERSION_25', 'VERSION_30'], true) ? $v : 'VERSION_30';
}

/**
 * Baut EbicsClient + lädt/erstellt Keyring. $mustExist=true verlangt einen
 * bereits erzeugten Keyring (für INI/HIA/HPB/Bank-Brief/Transaktionen).
 *
 * @return array{0:EbicsClient,1:object,2:FileKeyringManager,3:string}
 */
/**
 * BTF-Felder (ServiceName, Scope, MsgName …) auf die echten Setter des Kontexts (BTD/BTU) mappen.
 * setParameter() fügt nur ein generisches <Parameter>-Element hinzu und lässt z.B. serviceName
 * uninitialisiert ("must not be accessed") — deshalb nur für unbekannte Felder.
 */
function btf_setzen($ctx, array $btf): void
{
    $btfMap = [
        'ServiceName' => 'setServiceName', 'Scope' => 'setScope',
        'ServiceOption' => 'setServiceOption', 'Container' => 'setContainerType',
        'ContainerType' => 'setContainerType', 'MsgName' => 'setMsgName',
        'MsgNameVariant' => 'setMsgNameVariant', 'MsgNameVersion' => 'setMsgNameVersion',
        'MsgNameFormat' => 'setMsgNameFormat',
    ];
    foreach ($btf as $k => $v) {
        if (isset($btfMap[$k]) && method_exists($ctx, $btfMap[$k])) {
            $ctx->{$btfMap[$k]}((string) $v);
        } elseif (method_exists($ctx, 'setParameter')) {
            $ctx->setParameter((string) $k, (string) $v);
        }
    }
}

/** Rohdaten einer Download-Antwort: ZIP entpacken, sonst unverändert; base64-Liste. */
function dateien_base64($raw): array
{
    $files = [];
    if ($raw === null || $raw === '') {
        return $files;
    }
    if (substr($raw, 0, 2) === 'PK') {
        $tmp = tempnam(sys_get_temp_dir(), 'ebz');
        file_put_contents($tmp, $raw);
        $zip = new ZipArchive();
        if ($zip->open($tmp) === true) {
            for ($i = 0; $i < $zip->numFiles; $i++) {
                $c = $zip->getFromIndex($i);
                if ($c !== false && $c !== '') { $files[] = base64_encode($c); }
            }
            $zip->close();
        }
        @unlink($tmp);
    } else {
        $files[] = base64_encode($raw);
    }
    return $files;
}

function build_client(array $in, bool $mustExist): array
{
    $path = keyring_path($in);
    $password = need($in, 'password');
    $version = ebics_version($in);
    $km = new FileKeyringManager();

    if (is_file($path)) {
        $keyring = $km->loadKeyring($path, $password, $version);
    } elseif ($mustExist) {
        throw new RuntimeException('Kein Keyring vorhanden — zuerst /keyring/create aufrufen.');
    } else {
        $keyring = $km->createKeyring($version);
        $keyring->setPassword($password);
    }

    $bank = new Bank(need($in, 'host_id'), need($in, 'host_url'));
    // EBICS 3.0 / Schweizer Banken: zertifikatsbasiert
    if ((bool) ($in['is_certified'] ?? true)) {
        $gen = new BankX509Generator();
        $gen->setCertificateOptionsByBank($bank);
        $keyring->setCertificateGenerator($gen);
    }
    $user = new User(need($in, 'partner_id'), need($in, 'user_id'));
    $client = new EbicsClient($bank, $user, $keyring);

    return [$client, $keyring, $km, $path];
}

function ok(array $extra = []): void
{
    echo json_encode(['ok' => true] + $extra, JSON_PRETTY_PRINT);
}

function fail(string $msg, int $http = 400, array $extra = []): void
{
    http_response_code($http);
    echo json_encode(['ok' => false, 'error' => $msg] + $extra, JSON_PRETTY_PRINT);
}

// ── Routing ───────────────────────────────────────────────────────────────────
$path = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH);

try {
    switch ($path) {

        case '/health':
            ok([
                'service' => 'bodyline-ebics-sidecar',
                'php'     => PHP_VERSION,
                'engine'  => 'ebics-api/ebics-client-php',
                'ext'     => [
                    'gmp' => extension_loaded('gmp'),
                    'bcmath' => extension_loaded('bcmath'),
                    'zip' => extension_loaded('zip'),
                    'openssl' => extension_loaded('openssl'),
                ],
            ]);
            break;

        case '/keyring/create': {
            $in = body();
            $path = keyring_path($in);
            if (is_file($path)) {
                ok(['created' => false, 'note' => 'Keyring existiert bereits.']);
                break;
            }
            [$client, $keyring, $km, $path] = build_client($in, false);
            $client->createUserSignatures();          // erzeugt A006/E002/X002
            $km->saveKeyring($client->getKeyring(), $path);
            @chmod($path, 0600);
            ok(['created' => true]);
            break;
        }

        case '/keyring/info': {
            $in = body();
            $path = keyring_path($in);
            ok(['exists' => is_file($path), 'version' => ebics_version($in)]);
            break;
        }

        case '/bank-letter': {
            $in = body();
            [$client] = build_client($in, true);
            $bl = new \EbicsApi\Ebics\EbicsBankLetter();
            $letter = $bl->prepareBankLetter($client->getBank(), $client->getUser(), $client->getKeyring());
            $fmt = strtolower((string) ($in['format'] ?? 'txt'));
            $formatter = match ($fmt) {
                'html'  => $bl->createHtmlBankLetterFormatter(),
                'pdf'   => $bl->createPdfBankLetterFormatter(),
                default => $bl->createTxtBankLetterFormatter(),
            };
            $content = $bl->formatBankLetter($letter, $formatter);
            if ($fmt === 'pdf') {
                ok(['format' => 'pdf', 'content_base64' => base64_encode($content)]);
            } else {
                ok(['format' => $fmt, 'content' => $content]);
            }
            break;
        }

        case '/ini': {
            $in = body();
            [$client, $keyring, $km, $path] = build_client($in, true);
            $client->executeStandardOrder(new INI());
            $km->saveKeyring($keyring, $path);
            ok(['step' => 'INI']);
            break;
        }

        case '/hia': {
            $in = body();
            [$client, $keyring, $km, $path] = build_client($in, true);
            $client->executeStandardOrder(new HIA());
            $km->saveKeyring($keyring, $path);
            ok(['step' => 'HIA']);
            break;
        }

        case '/hpb': {
            $in = body();
            [$client, $keyring, $km, $path] = build_client($in, true);
            $client->executeInitializationOrder(new HPB());
            $km->saveKeyring($keyring, $path);
            ok(['step' => 'HPB', 'bank_keys' => true]);
            break;
        }

        case '/download': {
            // BTD — z.B. camt.053/054. BTF-Parameter bank-/serviceabhängig,
            // werden von Bodyline übergeben (z.B. ServiceName=EOP, MsgName=camt.053, MsgNameVersion=08).
            $in = body();
            [$client] = build_client($in, true);
            $ctx = new BTDContext();
            // Bekannte BTF-Felder auf die echten Service-Setter mappen (EBICS 3.0 BTD).
            btf_setzen($ctx, (array) ($in['btf'] ?? []));
            // TEXT = keine Extraktion im Order-Flow (vermeidet Crash bei unzipped XML);
            // ZIP/XML der Roh-Order-Daten behandeln wir danach selbst.
            $ctx->setParserFormat((string) ($in['parser_format'] ?? 'text'));
            $start = !empty($in['start']) ? new DateTimeImmutable($in['start']) : null;
            $end   = !empty($in['end']) ? new DateTimeImmutable($in['end']) : null;
            $result = $client->executeDownloadOrder(new BTD($ctx, $start, $end));
            $files = [];
            $raw = null;
            try { $raw = $result->getData(); } catch (\Throwable $e) { $raw = null; }
            if ($raw !== null && $raw !== '') {
                if (substr($raw, 0, 2) === 'PK') {
                    // ZIP-Container (Schweizer camt) -> einzelne Dateien entpacken
                    $tmp = tempnam(sys_get_temp_dir(), 'ebz');
                    file_put_contents($tmp, $raw);
                    $zip = new ZipArchive();
                    if ($zip->open($tmp) === true) {
                        for ($i = 0; $i < $zip->numFiles; $i++) {
                            $c = $zip->getFromIndex($i);
                            if ($c !== false && $c !== '') { $files[] = base64_encode($c); }
                        }
                        $zip->close();
                    }
                    @unlink($tmp);
                } else {
                    // plain camt-XML
                    $files[] = base64_encode($raw);
                }
            }
            ok(['files_base64' => $files, 'count' => count($files)]);
            break;
        }

        case '/hac': {
            // Kundenprotokoll (pain.002): Status aller gesendeten und abgeholten Aufträge
            $in = body();
            [$client] = build_client($in, true);
            $start = !empty($in['start']) ? new DateTimeImmutable($in['start']) : null;
            $end   = !empty($in['end']) ? new DateTimeImmutable($in['end']) : null;
            $result = $client->executeDownloadOrder(new HAC($start, $end));
            $raw = null;
            try { $raw = $result->getData(); } catch (\Throwable $e) { $raw = null; }
            $files = dateien_base64($raw);
            ok(['files_base64' => $files, 'count' => count($files)]);
            break;
        }

        case '/haa': {
            // Für diesen Teilnehmer freigeschaltete Auftragsarten (BTF-Liste der Bank)
            $in = body();
            [$client] = build_client($in, true);
            $result = $client->executeDownloadOrder(new HAA());
            $raw = null;
            try { $raw = $result->getData(); } catch (\Throwable $e) { $raw = null; }
            $files = dateien_base64($raw);
            ok(['files_base64' => $files, 'count' => count($files)]);
            break;
        }

        default:
            fail('not_found', 404, ['path' => $path]);
    }
} catch (EbicsResponseExceptionInterface $e) {
    // Fehler von der Bank (EBICS-Antwortcode)
    fail('ebics_response_error', 502, [
        'code'    => method_exists($e, 'getResponseCode') ? $e->getResponseCode() : null,
        'meaning' => method_exists($e, 'getMeaning') ? $e->getMeaning() : null,
        'message' => $e->getMessage(),
    ]);
} catch (Throwable $e) {
    fail('sidecar_error', 500, [
        'type'    => get_class($e),
        'message' => $e->getMessage(),
    ]);
}
