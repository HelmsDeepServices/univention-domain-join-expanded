<!--
SPDX-FileCopyrightText: 2017-2025 Univention GmbH
SPDX-License-Identifier: AGPL-3.0-only
-->
# Univention Domain Join Expanded

This is an assistant for joining Ubuntu, Debian, Rocky Linux, and other computers into Univention Corporate
Server (UCS) domains. It is based off the official Univention Domain Join package for Ubuntu 24.04 LTS. 
It will perform the following steps for you:

- Create an LDAP object for your Ubuntu computer on UCS
- Configure DNS
- Configure Kerberos
- Configure the login manager, if necessary
- Configure PAM
- Configure SSSD
- (Optional) Configure NTP
  - NTP configuration supports `chrony`, `ntpd`, `ntpsec`, and `systemd-timesyncd`. The script auto-detects the time synchronization service in use and configures the UCS DC as the preferred NTP server. If no supported service is found, it falls back to a one-time `ntpdate` synchronization.
- (Optional) Configures ldap_access_filter in SSSD. Restrict which users/groups can log in. 
- (Optional) Configure sync of SSH keys from the LDAP directory if the univention-ssh-key-sync Cool Solution is set up on your Domain Controller. 
  - https://help.univention.com/t/cool-solution-sync-ssh-keys-via-ldap/21315
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-ssh-key-sync
- (Optional) Configure the sudo LDAP feature to search your LDAP directory for sudo-rules created by the univention-sudo-ldap-server Cool Solution on your Domain Controller. This replicates the functionality of univention-sudo-ldap-host on non-UCS linux systems. 
  - https://help.univention.com/t/cool-solution-setup-sudo-with-ldap-on-multiserver-environments/21963
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-sudo-ldap-host
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-sudo-ldap-server
  - http://www.sudo.ws/sudo/sudoers.ldap.man.html
  
Univention Domain Join Extended supports the following Linux distributions:

- `ubuntu2604`
  - Ubuntu 26.04 LTS („Resolute Raccoon")
  - Ubuntu 26.04 LTS LXC (Proxmox)
- `ubuntu2404`
  - Ubuntu 24.04 LTS („Noble Numbat")
  - Ubuntu 24.04 LTS LXC (Proxmox)
- `ubuntu2204`
  - Ubuntu 22.04 LTS („Jammy Jellyfish“)
  - Ubuntu 22.04 LTS LXC (Proxmox)
  - Linux Mint 21 („Vanessa“)
- `debian13`
  - Debian 13 („Trixie“))
  - Debian 13 LXC (Proxmox)
  - Proxmox VE 7
- `debian12`
  - Debian 12 („Bookworm“))
  - Debian 12 LXC (Proxmox)
- `rocky10`
  - Rocky Linux 10.0 („Red Quartz“))
  - Rocky Linux 10.0 LXC (Proxmox)
- `rocky9`
  - Rocky Linux 9.8 („Blue Onyx“))
  - Rocky Linux 9.8 LXC (Proxmox)

Univention Domain Join Extended has been tested on UCS 5.2 domains. 

Univention Domain Join Extended supports the Gnome and Unity desktop environments. The
configuration of the login manager of other desktop environments may not work,
but can be skipped using the `--skip-login-manager` parameter of the
`univention-domain-join-cli` tool.

# Limitations:

- The `gui.py` has not been tested. Currently only tested with `cli.py` and the `--skip-login-manager` flag.
- No apt or yum repository exists for these modifications (yet). Execution of these scripts is accomplished using a Python venv, please see below for instructions. 
- Support for any Desktop Environments outside of the versions supported in the origonal/official Univention Domain Join application is not yet implemented. This would include newer Unity/GNOME versions found in OS versions newer than Ubuntu 24.04. However, if using a DE that uses SDDM (Such as KDE) you probably do not need to make any changes to it's config, as the SSSD and PAM configuration steps of these scripts may be enough to make it functional. Simply use `--skip-login-manager` in these cases. 
- If using `--config-sudo` on Ubuntu 26.04: The new rust-based `sudo-rs` does not support sudoers lookup via sssd like the traditional `sudo.ws` does. Since by default, the `sudo` command uses `sudo-rs`, domain users will have to use `sudo.ws` explicitly. To work around this issue, this script will prompt you to install a wrapper that uses `sudo.ws` by default for domain users and retains `sudo-rs` for local users. This wrapper is optional, as sudo will still be configured either way, and domain users can simply run `sudo.ws` if not using the wrapper. Once `sudo-rs` gains this feature, a future update of this script will remove the wrapper if installed on an updated system. Please see Ubuntu bug #2130433.

# Usage Reccomendations

```shell
usage: cli.py [-h] [--username USERNAME] [--password PASSWORD] [--password-file FILE] [--skip-login-manager] [--domain DOMAIN] [--dc-ip IP]
              [--force-ucs-dns] [--no-ntp-update] [--logfile FILE]

Tool for joining a client computer into an UCS domain.

options:
  -h, --help            show this help message and exit
  --username USERNAME   User name of a domain administrator
  --password PASSWORD   Password for the domain administrator
  --password-file FILE  Path to a file, containing the password for the domain administrator
  --skip-login-manager  Do not configure the login manager
  --config-ssh          Configure SSH to check SSH keys against LDAP directory (compatibility with ssh key attributes added with cool-solutions/univention-ssh-key-sync)
  --config-sudo         Configure sudo to use LDAP for sudoers rules (similar to cool-solutions/univention-sudo-ldap-host, compatibility with sudo-rules created with cool-solutions/univention-sudo-ldap-server)
  --login-filter FILTER LDAP filter to restrict which users/groups can log in (e.g., "(memberOf=cn=allowed_group,cn=groups,dc=example,dc=com)"). Configures ldap_access_filter in SSSD.
  --domain DOMAIN       Domain name. Can be left out if the domain is configured for this system
  --dc-ip IP            IP address of the UCS domain controller to join to. Can be used if --domain does not work. If unsure, use the IP of the UCS Master
  --force-ucs-dns       Change the system DNS settings and set the UCS DC as DNS nameserver (default is to use the standard network settings, but make
                        sure the your system can resolve the hostname of the UCS DC and the UCS master system)
  --no-ntp-update       Do not synchronize time with the DC via ntp
  --logfile, -L FILE    Path to log file /var/log/univention/domain-join-cli.log
```

- When using the CLI on a machine with no supported desktop environment installed, use `--skip-login-manager`
- When using the CLI inside a Proxmox LXC container, use `--no-ntp-update` since NTP is handled on the host OS. Ensure that your Proxmox host is configured to use the NTP server of your Univention Corperate Server instance. 
- When using an unsupported Desktop Environment such as:
  - Unity/GNOME versions found in OS newer than Ubuntu 24.04
  - Any other Desktop Environments such as KDE      
  
  Use `--skip-login-manager`. In some cases, such as KDE and SDDM, you may not need to perform any additional changes to make your GUI login manager work. The "login manager" updates that are part of these scripts are only intended/nessisary for Unity/GNOME. 

# Download and Installation

Use these steps to build and install the source within a Python venv to allow execution of the script without installation to the system. 

## Clone the repository 

```shell
git clone https://github.com/HelmsDeepServices/univention-domain-join-expanded.git
```

## Install Dependencies:

Run the appropriate script from the dependencies/ directory for your OS as root.

```shell
sudo univention-domain-join-expanded/dependencies/debian12.sh
```

## Create a Virtual Environment, enter it, then install the source into the Virtual Environment.

```shell
cd univention-domain-join-expanded/
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

## Attempt to run the `univention-domain-join-cli` tool and test root privileges.

```shell
sudo .venv/bin/python scripts/cli.py --help
```

## Execution and Cleanup

If you see the help text, the `univention-domain-join-cli` tool should now be functional. Simply replace `--help` in the command above with the flags you need. When finished, you can safely remove the git directory `univention-domain-join-expanded/` completely, as well as some dependencies by running the dependency script you ran origonally with the `-c` flag: 

```shell
sudo univention-domain-join-expanded/dependencies/debian12.sh -c
```

# Notes for `--config-ssh`

This script creates a computer LDAP object for your machine with an associated password used as the LDAP bind credentials. This computer object is added as a member of the Computers group. You need to ensure members of the Computers group have access to read the ssh key attributes of your LDAP object. I had to accomplish this by modifying the default ssh-key-attributes ACL at `/etc/univention/templates/files/etc/ldap/slapd.conf.d/65ssh-key-attributes-acl` on my Domain Controller to the below:

```shell
# start 65ssh-key-attributes

@!@

base = configRegistry.get("ldap/base")
if (
    configRegistry.get("ldap/server/type") == "master"
    or configRegistry.get("ldap/server/type") == "domaincontroller_backup"
):
    access = "write"
else:
    access = "read"

print("# Nur Domain Admins duerfen SSH keys an Nutzerobjekten aendern")
print("access to attrs=sshAttributes,sshPublicKey")
print(
    f'\tby group/univentionGroup/uniqueMember="cn=Domain Admins,cn=groups,{base}" {access}'
)
print(
    f'\tby group/univentionGroup/uniqueMember="cn=Computers,cn=groups,{base}" read'
)
print("\tby * +0 break")

@!@
# end 65ssh-key-attributes
```

# Notes for `--config-sudo`

For best stability and compatability, I had to make sure the hostnames in my sudo-ldap rules on my Domain Controller were simply [hostname] and not the FQDN [hostname].[domain.com]. This could be something specific to my own environment, but in my case it was necessary.

To allow a user to have sudo access for any command and/or to any computer, simply put `ALL` for the Hosts and/or Command field within the sudo-rule in your Domain Controller. 

# Notes for `--login-filter`

The `--login-filter` option allows you to restrict which users or groups can log into the machine by configuring the `ldap_access_filter` in SSSD. This uses standard LDAP filter syntax and is evaluated against the user's LDAP entry during login.

**Examples:**

- Allow only members of a specific group:
  ```bash
  --login-filter "(memberOf=cn=allowed_group,cn=groups,dc=example,dc=com)"
  ```

- Allow only users with a specific attribute:
  ```bash
  --login-filter "(department=IT)"
  ```

- Allow members of multiple groups (using OR):
  ```bash
  --login-filter "(|(memberOf=cn=group1,cn=groups,dc=example,dc=com)(memberOf=cn=group2,cn=groups,dc=example,dc=com))"
  ```

**Important notes:**

- The filter is applied locally on each machine via SSSD configuration
- Group membership must be centrally managed in UCS LDAP via the UMC
- This is not a UCS UCR policy - it's local SSSD configuration that references UCS LDAP groups
- Without this option, all domain users who can authenticate will be able to log in
- Test your filter carefully to avoid locking yourself out  

# Doc

Documentation on how to build and release this package to launchpad can be found [here](doc/dev.md)

# License

Univention Domain Join is built on top of many existing open source projects
which use their own licenses. The source code of all parts written by
Univention is licensed under the AGPLv3 . Please see the
[license file](./LICENSE) for more information.
