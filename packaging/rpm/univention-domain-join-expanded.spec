%global srcname univention-domain-join-expanded
%global pkgname univention-domain-join-expanded

Name:           %{pkgname}
Epoch:          1
Version:        1.0.0
Release:        1%{?dist}
Summary:        UCS Domain Join Assistant (expanded)

License:        AGPL-3.0-only
URL:            https://github.com/HelmsDeepServices/univention-domain-join-expanded
Source0:        %{srcname}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  python3-setuptools
BuildRequires:  python3-wheel
Requires:       python3

%description
Config-driven, idempotent assistant for joining Linux clients into a
Univention Corporate Server domain.

%package -n python3-univention-domain-join-expanded
Summary:        Python modules used by univention-domain-join-expanded
Provides:       python3-univention-domain-join
Obsoletes:      python3-univention-domain-join < 1.0
Conflicts:      python3-univention-domain-join

%description -n python3-univention-domain-join-expanded
The join engine, configuration/state schema and command line interface. The
engine uses only the Python standard library.

%package -n univention-domain-join-expanded-cli
Summary:        Join a Linux client into an UCS domain (command line)
Requires:       python3-univention-domain-join-expanded = %{epoch}:%{version}-%{release}
Requires:       sssd sssd-common sssd-ldap sssd-krb5 sssd-tools
Requires:       authselect oddjob-mkhomedir
Requires:       krb5-workstation openldap-clients
Requires:       sshpass chrony wget sudo
Provides:       univention-domain-join-cli
Obsoletes:      univention-domain-join-cli < 1.0
Conflicts:      univention-domain-join-cli

%description -n univention-domain-join-expanded-cli
Non-interactive command line tool driven by a configuration file.

%package -n univention-domain-join-expanded-gui
Summary:        Join a Linux client into an UCS domain (graphical user interface)
Requires:       python3-univention-domain-join-expanded = %{epoch}:%{version}-%{release}
Requires:       univention-domain-join-expanded-cli = %{epoch}:%{version}-%{release}
Requires:       python3-pyqt5 polkit
Provides:       univention-domain-join
Obsoletes:      univention-domain-join < 1.0
Conflicts:      univention-domain-join

%description -n univention-domain-join-expanded-gui
Qt based graphical user interface that runs unprivileged and elevates via
pkexec.

%package -n univention-domain-join-expanded-tui
Summary:        Join a Linux client into an UCS domain (text user interface)
Requires:       python3-univention-domain-join-expanded = %{epoch}:%{version}-%{release}
Requires:       univention-domain-join-expanded-cli = %{epoch}:%{version}-%{release}
Requires:       dialog

%description -n univention-domain-join-expanded-tui
Dialog/whiptail based text user interface.

%prep
%setup -q -n %{srcname}-%{version}

%build
%py3_build

%install
%py3_install
# The console_scripts entry points declared in setup.cfg are installed to
# %{_bindir} by %py3_install; strip them and ship explicit launchers instead so
# the wrapper subpackages own the binaries (same split as the .deb packages).
rm -f %{buildroot}%{_bindir}/univention-domain-join*
install -d %{buildroot}%{_bindir}
printf '#!/bin/sh\nexec python3 -m univention_domain_join.cli "$@"\n' > %{buildroot}%{_bindir}/univention-domain-join-cli
printf '#!/bin/sh\nexec python3 -m univention_domain_join.tui "$@"\n' > %{buildroot}%{_bindir}/univention-domain-join-tui
printf '#!/bin/sh\nexec python3 -m univention_domain_join.gui "$@"\n' > %{buildroot}%{_bindir}/univention-domain-join
chmod 0755 %{buildroot}%{_bindir}/univention-domain-join*
install -d %{buildroot}%{_datadir}/applications %{buildroot}%{_datadir}/pixmaps %{buildroot}%{_datadir}/polkit-1/actions
install -m 0644 univention-domain-join.desktop %{buildroot}%{_datadir}/applications/
install -m 0644 univention-domain-join.svg %{buildroot}%{_datadir}/pixmaps/
install -m 0644 com.univention.univention-domain-join.policy %{buildroot}%{_datadir}/polkit-1/actions/

%files -n python3-univention-domain-join-expanded
# Glob the package directory and the dist-info/egg-info so the metadata is owned
# (an unowned dist-info/egg-info makes rpmbuild fail with 'installed but
# unpackaged files').
%{python3_sitelib}/univention_domain_join
%{python3_sitelib}/univention_domain_join_expanded-*

%files -n univention-domain-join-expanded-cli
%{_bindir}/univention-domain-join-cli

%files -n univention-domain-join-expanded-tui
%{_bindir}/univention-domain-join-tui

%files -n univention-domain-join-expanded-gui
%{_bindir}/univention-domain-join
%{_datadir}/applications/univention-domain-join.desktop
%{_datadir}/pixmaps/univention-domain-join.svg
%{_datadir}/polkit-1/actions/com.univention.univention-domain-join.policy

%changelog
* Thu Dec 25 2026 Univention GmbH <packages@univention.de> - 1:1.0.0-1
- Initial config-driven, idempotent rewrite.
