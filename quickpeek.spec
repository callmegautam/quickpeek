Name:           quickpeek
Version:        0.2.0
Release:        1%{?dist}
Summary:        Quick Look style previews for the file selected in Dolphin
License:        MIT
URL:            https://github.com/callmegautam/quickpeek
Source0:        %{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  desktop-file-utils

Requires:       at-spi2-core
Requires:       python3-gobject
Requires:       python3-pyside6
Recommends:     python3-pygments
Suggests:       libreoffice

%description
Select a file in Dolphin, press Ctrl+Space, and it opens in a lightweight
preview window on KDE Plasma.

%prep
%autosetup

%build

%install
install -Dpm755 quickpeek.py %{buildroot}%{_bindir}/quickpeek
%py3_shebang_fix %{buildroot}%{_bindir}/quickpeek
install -Dpm644 quickpeek.desktop %{buildroot}%{_datadir}/applications/quickpeek.desktop
install -Dpm644 quickpeek.desktop %{buildroot}%{_sysconfdir}/xdg/autostart/quickpeek.desktop

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/quickpeek.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/quickpeek
%{_datadir}/applications/quickpeek.desktop
%config(noreplace) %{_sysconfdir}/xdg/autostart/quickpeek.desktop

%changelog
* Wed Dec 30 2026 Gautam Suthar <iamgautamsuthar@outlook.com> - 0.2.0-1
- Syntax highlighting, office, epub and font previews, non-English Dolphin support
