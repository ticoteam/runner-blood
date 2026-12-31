/* Additional address checks for the opt-in browser exit. Included in live.c
 * so the OPEN_SOCKET check runs on the same sockaddr curl will connect to. */
#ifdef __APPLE__
#include <sys/sysctl.h>
#include <net/route.h>
#endif

static int exit_gateway(const struct address *a) {
#ifdef __linux__
    FILE *table = fopen(a->n == 4 ? "/proc/net/route" : "/proc/net/ipv6_route", "re");
    if (!table) return 1;
    char line[1024];
    int found = 0;
    while (fgets(line, sizeof line, table)) {
        if (a->n == 4) {
            unsigned ip;
            if (sscanf(line, "%*s %*s %8x", &ip) == 1 && ip && !memcmp(&ip, a->b, 4)) found = 1;
        } else {
            char next[33];
            if (sscanf(line, "%*s %*s %*s %*s %32s", next) != 1 || strlen(next) != 32) continue;
            size_t i = 0;
            for (; i < 16; ++i) {
                unsigned byte;
                if (sscanf(next + i * 2, "%2x", &byte) != 1 || byte != a->b[i]) break;
            }
            if (i == 16) found = 1;
        }
        if (found) break;
    }
    found |= ferror(table) != 0;
    fclose(table);
    return found;
#elif defined(__APPLE__)
    int mib[] = {CTL_NET, PF_ROUTE, 0, a->n == 4 ? AF_INET : AF_INET6, NET_RT_FLAGS, RTF_GATEWAY};
    size_t len = 0;
    if (sysctl(mib, 6, NULL, &len, NULL, 0) || len > 8 * 1024 * 1024) return 1;
    if (!len) return 0;
    char *data = malloc(len);
    if (!data) return 1;
    int found = sysctl(mib, 6, data, &len, NULL, 0) != 0;
    for (size_t at = 0; !found && at < len;) {
        if (len - at < sizeof(struct rt_msghdr)) { found = 1; break; }
        struct rt_msghdr entry;
        memcpy(&entry, data + at, sizeof entry);
        if (entry.rtm_msglen < sizeof entry || entry.rtm_msglen > len - at) { found = 1; break; }
        size_t offset = sizeof entry;
        for (int i = 0; i <= RTAX_GATEWAY; i++) {
            if (!(entry.rtm_addrs & (1 << i))) continue;
            if (offset + 2 > entry.rtm_msglen) { found = 1; break; }
            const struct sockaddr *s = (const struct sockaddr *)(void *)(data + at + offset);
            if (offset + s->sa_len > entry.rtm_msglen) { found = 1; break; }
            struct address gateway;
            if (i == RTAX_GATEWAY &&
                ((s->sa_family == AF_INET && s->sa_len >= sizeof(struct sockaddr_in)) ||
                 (s->sa_family == AF_INET6 && s->sa_len >= sizeof(struct sockaddr_in6))) &&
                plain(s, &gateway) && gateway.n == a->n && !memcmp(a->b, gateway.b, a->n)) found = 1;
            offset += s->sa_len ? (s->sa_len + 3u) & ~3u : 4;
        }
        at += entry.rtm_msglen;
    }
    free(data);
    return found;
#else
    (void)a;
    return 1;
#endif
}

static int exit_local(const struct address *a) {
    struct ifaddrs *list = NULL;
    if (getifaddrs(&list)) return 1;
    int found = 0;
    for (struct ifaddrs *i = list; i && !found; i = i->ifa_next) {
        struct address peer;
        if ((i->ifa_flags & IFF_POINTOPOINT) && i->ifa_dstaddr && plain(i->ifa_dstaddr, &peer) &&
            peer.n == a->n && !memcmp(peer.b, a->b, a->n)) found = 1;
        if (a->n == 16 && (a->b[0] & 0xe0) == 0x20 && i->ifa_addr && plain(i->ifa_addr, &peer) &&
            peer.n == 16 && !memcmp(peer.b, a->b, 8)) found = 1;
    }
    freeifaddrs(list);
    return found || exit_gateway(a);
}

static int exit_allowed(const struct address *a, const char *deny, int ipv4_known) {
    if (!permitted(a, 0, deny) || exit_local(a)) return 0;
    if (a->n == 4) return ipv4_known;
    static const uint8_t nat64[12] = {0x00, 0x64, 0xff, 0x9b};
    const uint8_t *ip = !memcmp(a->b, nat64, 12) ? a->b + 12 :
                        (a->b[0] == 0x20 && a->b[1] == 0x02 ? a->b + 2 : NULL);
    if (!ip) return 1;
    struct address carried_ip = {.n = 4};
    memcpy(carried_ip.b, ip, 4);
    return ipv4_known && permitted(&carried_ip, 0, deny) && !exit_local(&carried_ip);
}

/* 0 for malformed, 4 for a public IPv4, 1 for any other valid address. */
int32_t dev_exit_address(const char *text, size_t n) {
    char name[INET6_ADDRSTRLEN + 1];
    struct address a;
    if (!terminated(text, n, name, sizeof name) || !parsed(name, &a)) return 0;
    return a.n == 4 && public4(carried(a.b)) ? 4 : 1;
}
