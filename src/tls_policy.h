/* Apply the same peer and hostname checks to every HTTPS connection.
 * A NULL CA path keeps libcurl's platform verifier. A selected file must be
 * usable as given and must never trigger a retry with another trust list. */
#ifndef RUNNER_TLS_POLICY
#define RUNNER_TLS_POLICY
#include <curl/curl.h>

static int runner_tls(CURL *easy, const char *ca, int proxy) {
#define TRUST_OPTION(name, value) do { if (curl_easy_setopt(easy, CURLOPT_##name, value) != CURLE_OK) return 0; } while (0)
    TRUST_OPTION(SSL_VERIFYPEER, 1L);
    TRUST_OPTION(SSL_VERIFYHOST, 2L);
    TRUST_OPTION(SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2);
    if (ca && ca[0]) {
        TRUST_OPTION(CAINFO, ca);
        /* An explicit file is the whole list. Some backends have no
         * additional directory and do not implement CAPATH. */
        CURLcode rc = curl_easy_setopt(easy, CURLOPT_CAPATH, (char *)NULL);
        if (rc != CURLE_OK && rc != CURLE_NOT_BUILT_IN) return 0;
    }
#if LIBCURL_VERSION_NUM >= 0x073400 && defined(CURL_VERSION_HTTPS_PROXY)
    const curl_version_info_data *info = curl_version_info(CURLVERSION_NOW);
    if (proxy) TRUST_OPTION(HEADEROPT, (long)CURLHEADER_SEPARATE);
    if (proxy && info && (info->features & CURL_VERSION_HTTPS_PROXY)) {
        TRUST_OPTION(PROXY_SSL_VERIFYPEER, 1L);
        TRUST_OPTION(PROXY_SSL_VERIFYHOST, 2L);
        TRUST_OPTION(PROXY_SSLVERSION, (long)CURL_SSLVERSION_TLSv1_2);
        if (ca && ca[0]) {
            TRUST_OPTION(PROXY_CAINFO, ca);
            CURLcode rc = curl_easy_setopt(easy, CURLOPT_PROXY_CAPATH, (char *)NULL);
            if (rc != CURLE_OK && rc != CURLE_NOT_BUILT_IN) return 0;
        }
    }
#else
    (void)proxy;
#endif
#undef TRUST_OPTION
    return 1;
}
#endif
