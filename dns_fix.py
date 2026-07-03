import socket
import dns.resolver
import logging

logger = logging.getLogger(__name__)

# Кэш для уже разрешенных доменов
resolved_cache = {}

def resolve_with_google_dns(hostname):
    """Принудительно резолвим через Google DNS"""
    if hostname in resolved_cache:
        return resolved_cache[hostname]
    
    try:
        resolver = dns.resolver.Resolver()
        resolver.nameservers = ['8.8.8.8', '8.8.4.4']
        answers = resolver.resolve(hostname, 'A')
        ip = str(answers[0])
        resolved_cache[hostname] = ip
        logger.info(f"✅ Разрешили {hostname} -> {ip}")
        return ip
    except Exception as e:
        logger.error(f"❌ Не удалось разрешить {hostname}: {e}")
        return None

original_getaddrinfo = socket.getaddrinfo

def patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    """Перехватываем запросы и подставляем правильные IP"""
    # Список доменов, которые нужно резолвить через Google DNS
    force_resolve_domains = [
        'open-api.bingx.com',
        'open-api-swap.bingx.com',
        'api.telegram.org'
    ]
    
    if any(domain in host for domain in force_resolve_domains):
        ip = resolve_with_google_dns(host)
        if ip:
            # Подменяем хост на IP, но сохраняем оригинальный host в другом месте?
            # К сожалению, socket.getaddrinfo не передает оригинальный host дальше.
            # Поэтому используем другой подход.
            pass
    
    return original_getaddrinfo(host, port, family, type, proto, flags)

# Применяем патч
socket.getaddrinfo = patched_getaddrinfo