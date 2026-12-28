//! `anyPublicOrigin`: which addresses a request may reach when its origin is
//! not listed. The check runs on the addresses that the connection then uses,
//! so a name cannot answer one way to the check and another to the request.
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use std::{
    collections::BTreeSet,
    error::Error,
    fmt,
    net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, ToSocketAddrs, UdpSocket},
    sync::Arc,
};

/// Whether a request to an unlisted origin may go to this address: a public
/// one that is not this machine's own.
pub(crate) fn reachable(address: IpAddr) -> bool {
    public(address) && !own(address)
}

/// Whether an interface of this machine has the address: only then can a
/// socket be bound to it. A machine that lets every address be bound
/// (`ip_nonlocal_bind`) has no unlisted origin left.
fn own(address: IpAddr) -> bool {
    UdpSocket::bind((address, 0)).is_ok()
}

/// Whether an address belongs to the public internet. Anything that is not
/// clearly public is not: this machine, private and local networks, the
/// addresses of cloud platforms for their own data, and special blocks.
fn public(address: IpAddr) -> bool {
    match address {
        IpAddr::V4(v4) => public_v4(v4),
        IpAddr::V6(v6) => public_v6(v6),
    }
}

fn public_v4(address: Ipv4Addr) -> bool {
    let [a, b, c, _] = address.octets();
    let special = a == 0
        || a == 10
        || a == 127
        // Shared address space, where some clouds keep their data.
        || (a == 100 && (64..128).contains(&b))
        // Link local, where most clouds keep their data.
        || (a == 169 && b == 254)
        || (a == 172 && (16..32).contains(&b))
        || (a == 192 && b == 0 && (c == 0 || c == 2))
        || (a == 192 && b == 88 && c == 99)
        || (a == 192 && b == 168)
        || (a == 198 && (b == 18 || b == 19))
        || (a == 198 && b == 51 && c == 100)
        || (a == 203 && b == 0 && c == 113)
        // The platform address of Azure, which looks public.
        || address == Ipv4Addr::new(168, 63, 129, 16)
        // Multicast, reserved and broadcast.
        || a >= 224;
    !special
}

fn public_v6(address: Ipv6Addr) -> bool {
    let [first, second, ..] = address.segments();
    // Only global unicast. Loopback, unique and link local, mapped and
    // translated IPv4 and multicast all lie outside it.
    (0x2000..0x4000).contains(&first)
        // Protocol assignments, with Teredo, and documentation.
        && !(first == 0x2001 && (second < 0x0200 || second == 0x0db8))
        // 6to4, which carries an IPv4 address of any kind.
        && first != 0x2002
        && !(first == 0x3fff && second < 0x1000)
}

/// A name led to an address that is not public.
#[derive(Debug)]
struct Refused;

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("not a public address")
    }
}

impl Error for Refused {}

/// Whether a request failed because `Public` refused the name.
pub(super) fn refused(error: &reqwest::Error) -> bool {
    let mut cause: Option<&(dyn Error + 'static)> = error.source();
    while let Some(inner) = cause {
        if inner.is::<Refused>() {
            return true;
        }
        cause = inner.source();
    }
    false
}

/// The resolver of requests to unlisted origins.
pub(crate) struct Public(pub(crate) fn(IpAddr) -> bool);

impl Resolve for Public {
    fn resolve(&self, name: Name) -> Resolving {
        let allowed = self.0;
        let host = name.as_str().to_owned();
        Box::pin(async move {
            // reqwest puts the port of the URL in place of 0.
            let found: Vec<SocketAddr> = tokio::task::spawn_blocking(move || {
                (host.as_str(), 0).to_socket_addrs().map(Iterator::collect)
            })
            .await??;
            // One private address among public ones refuses the name.
            if found.is_empty() || !found.iter().all(|a| allowed(a.ip())) {
                return Err(Box::new(Refused) as Box<dyn Error + Send + Sync>);
            }
            Ok(Box::new(found.into_iter()) as Addrs)
        })
    }
}

/// The resolver of listed origins where some are asked over plain HTTP. Such a
/// name must lead to private addresses only. Other names are not judged here.
pub(super) struct Beside(pub(super) Arc<BTreeSet<String>>);

impl Resolve for Beside {
    fn resolve(&self, name: Name) -> Resolving {
        if self.0.contains(&name.as_str().to_ascii_lowercase()) {
            return Public(|ip| crate::redis::near(ip, true)).resolve(name);
        }
        Public(|_| true).resolve(name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_beside_the_program_has_to_lead_to_private_addresses() {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let beside = Beside(Arc::new(BTreeSet::from(["localhost".to_owned()])));
        let ask = |name: &str| runtime.block_on(beside.resolve(name.parse().unwrap()));
        assert!(
            ask("localhost").is_ok_and(|found| found.into_iter().all(|a| a.ip().is_loopback()))
        );
        // A public address for such a name refuses it, whatever it was before.
        let refused = Beside(Arc::new(BTreeSet::from(["93.184.216.34".to_owned()])));
        assert!(
            runtime
                .block_on(refused.resolve("93.184.216.34".parse().unwrap()))
                .is_err()
        );
    }

    #[test]
    fn the_addresses_of_this_machine_are_its_own() {
        let mut here = vec!["127.0.0.1".parse().unwrap()];
        // The address this machine would send from. No packet goes out.
        let socket = UdpSocket::bind("0.0.0.0:0").unwrap();
        if socket.connect("192.0.2.1:9").is_ok() {
            here.push(socket.local_addr().unwrap().ip());
        }
        for address in here {
            assert!(own(address), "{address}");
            assert!(!reachable(address), "{address}");
        }
        for address in ["8.8.8.8", "2606:4700:4700::1111"] {
            let address = address.parse().unwrap();
            assert!(!own(address), "{address}");
            assert!(reachable(address), "{address}");
        }
    }

    #[test]
    fn only_public_addresses_are_public() {
        for address in [
            "1.1.1.1",
            "8.8.8.8",
            "93.184.215.14",
            "100.63.255.255",
            "100.128.0.0",
            "172.15.255.255",
            "172.32.0.0",
            "169.253.0.1",
            "223.255.255.255",
            "2606:4700:4700::1111",
            "2001:4860:4860::8888",
            "2a00:1450::1",
        ] {
            assert!(public(address.parse().unwrap()), "{address}");
        }
        for address in [
            "0.0.0.0",
            "0.1.2.3",
            "10.0.0.1",
            "100.64.0.1",
            "100.100.100.200",
            "127.0.0.1",
            "127.255.255.254",
            "168.63.129.16",
            "169.254.0.1",
            "169.254.169.254",
            "169.254.170.2",
            "172.16.0.1",
            "172.31.255.255",
            "192.0.0.192",
            "192.0.2.1",
            "192.88.99.1",
            "192.168.1.1",
            "198.18.0.1",
            "198.19.255.255",
            "198.51.100.1",
            "203.0.113.1",
            "224.0.0.1",
            "240.0.0.1",
            "255.255.255.255",
            "::",
            "::1",
            "::127.0.0.1",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "::ffff:8.8.8.8",
            "64:ff9b::7f00:1",
            "64:ff9b:1::1",
            "100::1",
            "2001::1",
            "2001:db8::1",
            "2002:7f00:1::",
            "3fff::1",
            "5f00::1",
            "fc00::1",
            "fd00:ec2::254",
            "fe80::1",
            "fec0::1",
            "ff02::1",
        ] {
            assert!(!public(address.parse().unwrap()), "{address}");
        }
    }
}
