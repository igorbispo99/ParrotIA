Name:           python-tkinterdnd2
Version:        0.7.0
Release:        %autorelease
Summary:        Python bindings for Tk native drag and drop

License:        MIT
URL:            https://github.com/Eliav2/tkinterdnd2
Source:         %{pypi_source tkinterdnd2}

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  python3-tkinter

%global _description %{expand:
TkinterDnD2 exposes native file drag and drop to Tkinter applications on
Windows, macOS and Linux. This package uses Fedora's native tkdnd extension
instead of upstream's bundled, precompiled platform libraries.}

%description %_description


%package -n     python3-tkinterdnd2
Summary:        %{summary}
Requires:       python3-tkinter
Requires:       tkdnd >= 2.9

%description -n python3-tkinterdnd2 %_description


%prep
%autosetup -p1 -n tkinterdnd2-%{version}
# _require appends a bundled-library directory, then asks Tcl to load tkdnd.
# Without a bundled directory, Tcl finds the system package on auto_path.
rm -rf tkinterdnd2/tkdnd


%generate_buildrequires
%pyproject_buildrequires


%build
%pyproject_wheel


%install
%pyproject_install
%pyproject_save_files -l tkinterdnd2


%check
%pyproject_check_import


%files -n python3-tkinterdnd2 -f %{pyproject_files}


%changelog
%autochangelog
