package install

import (
	"bytes"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/thecrateapp/crate/app/installer/internal/assets"
	"github.com/thecrateapp/crate/app/installer/internal/envfile"
)

func TestApplyPreparesTheCatalogDirectoriesOnlyWithTheBrainProfile(t *testing.T) {
	m := loadManifest(t)
	for _, tc := range []struct {
		name     string
		profiles []string
		want     bool
	}{
		{"brain on", []string{"soulseek", "brain"}, true},
		{"brain off", []string{"soulseek"}, false},
		{"profiles kept as they were", nil, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			cfg := Defaults(dir)
			cfg.Profiles = tc.profiles

			if err := Apply(m, cfg, nil); err != nil {
				t.Fatal(err)
			}

			root := filepath.Join(cfg.DataDir, "crate-brain")
			for _, sub := range []string{"catalog/incoming", "catalog/status", "state"} {
				_, err := os.Stat(filepath.Join(root, sub))
				if (err == nil) != tc.want {
					t.Errorf("%s exists = %v, want %v", sub, err == nil, tc.want)
				}
			}
		})
	}
}

func TestApplyPreparesACustomCatalogDirectory(t *testing.T) {
	m := loadManifest(t)
	dir := t.TempDir()
	cfg := Defaults(dir)
	cfg.Profiles = []string{"brain"}
	custom := filepath.Join(t.TempDir(), "catalog")
	cfg.Integrations = map[string]string{"CRATE_BRAIN_CATALOG_DIR": custom}

	if err := Apply(m, cfg, nil); err != nil {
		t.Fatal(err)
	}

	for _, sub := range []string{"incoming", "status"} {
		if _, err := os.Stat(filepath.Join(custom, sub)); err != nil {
			t.Errorf("%s: %v", sub, err)
		}
	}
}

func TestApplyWritesAWorkingInstallation(t *testing.T) {
	m := loadManifest(t)
	dir := t.TempDir()
	cfg := Defaults(dir)
	cfg.Access, cfg.Domain = AccessCloudflare, "music.example.com"

	if err := Apply(m, cfg, nil); err != nil {
		t.Fatal(err)
	}

	for _, action := range Plan(cfg) {
		if _, err := os.Stat(action.Path); err != nil {
			t.Errorf("%s: %v", action.Description, err)
		}
	}
	env, err := envfile.Read(EnvPath(dir))
	if err != nil {
		t.Fatal(err)
	}
	if got, _ := env.Get("MUSIC_DIR"); got != cfg.MusicDir {
		t.Errorf("MUSIC_DIR = %q", got)
	}
	info, _ := os.Stat(EnvPath(dir))
	if info.Mode().Perm() != 0o600 {
		t.Errorf(".env mode %v, want 0600", info.Mode().Perm())
	}
	static, _ := os.ReadFile(filepath.Join(cfg.DataDir, "traefik", "traefik.yml"))
	if !strings.Contains(string(static), "email: admin@music.example.com") {
		t.Error("cloudflare mode must configure Let's Encrypt")
	}
	acme, _ := os.Stat(filepath.Join(cfg.DataDir, "traefik", "acme.json"))
	if acme.Mode().Perm() != 0o600 {
		t.Errorf("acme.json mode %v, want 0600", acme.Mode().Perm())
	}
}

func TestApplyWritesTheReadplaneProxyConfiguration(t *testing.T) {
	dir := t.TempDir()
	if err := Apply(loadManifest(t), Defaults(dir), nil); err != nil {
		t.Fatal(err)
	}
	want, err := assets.Read(assets.FederationRoutes)
	if err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(filepath.Join(dir, "deploy", "traefik", "federation-readplane.yml"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, want) {
		t.Error("the installed readplane proxy configuration differs from the embedded asset")
	}
}

func TestApplyWritesEveryRepositoryFileTheComposeMounts(t *testing.T) {
	dir := t.TempDir()
	if err := Apply(loadManifest(t), Defaults(dir), nil); err != nil {
		t.Fatal(err)
	}
	compose, err := assets.Read(assets.Compose)
	if err != nil {
		t.Fatal(err)
	}
	mounts := regexp.MustCompile(`(?m)^\s+- \./(deploy/[^:\s]+):`).FindAllStringSubmatch(string(compose), -1)
	if len(mounts) == 0 {
		t.Fatal("the compose file mounts no deploy files")
	}
	for _, mount := range mounts {
		if _, err := os.Stat(filepath.Join(dir, filepath.FromSlash(mount[1]))); err != nil {
			t.Errorf("%s is mounted but not installed: %v", mount[1], err)
		}
	}
	want, err := assets.Read(assets.DockerProxy)
	if err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(filepath.Join(dir, "deploy", "docker-proxy", "haproxy.cfg"))
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, want) {
		t.Error("the installed Docker API proxy configuration differs from the embedded asset")
	}
}

func TestReapplyKeepsSecretsAndManualEdits(t *testing.T) {
	m := loadManifest(t)
	dir := t.TempDir()
	cfg := Defaults(dir)
	if err := Apply(m, cfg, nil); err != nil {
		t.Fatal(err)
	}
	first, _ := envfile.Read(EnvPath(dir))
	jwt, _ := first.Get("JWT_SECRET")
	data, _ := os.ReadFile(EnvPath(dir))
	os.WriteFile(EnvPath(dir), append(data, []byte("MY_TWEAK=\"on\"\n")...), 0o600)

	existing, err := ReadExisting(dir)
	if err != nil {
		t.Fatal(err)
	}
	cfg.Timezone = "Europe/Madrid"
	if err := Apply(m, cfg, existing); err != nil {
		t.Fatal(err)
	}

	second, _ := envfile.Read(EnvPath(dir))
	if got, _ := second.Get("JWT_SECRET"); got != jwt {
		t.Error("reapplying rotated JWT_SECRET")
	}
	if got, _ := second.Get("MY_TWEAK"); got != "on" {
		t.Error("reapplying dropped a manual setting")
	}
	if got, _ := second.Get("TZ"); got != "Europe/Madrid" {
		t.Errorf("TZ = %q", got)
	}
}

func TestPortsModeTraefikHasNoCertificates(t *testing.T) {
	if strings.Contains(TraefikStatic(Defaults("/srv/crate")), "certificatesResolvers") {
		t.Error("ports mode must not request certificates")
	}
}

func TestTraefikExposesRouterMetricsOnAnInternalEntrypoint(t *testing.T) {
	cloudflare := Defaults("/srv/crate")
	cloudflare.Access = AccessCloudflare
	cloudflare.Domain = "example.com"
	for name, cfg := range map[string]Config{
		"ports":      Defaults("/srv/crate"),
		"cloudflare": cloudflare,
	} {
		static := TraefikStatic(cfg)
		for _, want := range []string{
			"  metrics:\n    address: \":8082\"",
			"metrics:\n  prometheus:\n    entryPoint: metrics",
			"    addRoutersLabels: true",
		} {
			if !strings.Contains(static, want) {
				t.Errorf("%s: traefik.yml lacks %q", name, want)
			}
		}
	}
}

func TestApplyWritesTheAgentSetupWithItsRepositoryLayout(t *testing.T) {
	dir := t.TempDir()
	if err := Apply(loadManifest(t), Defaults(dir), nil); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{
		"scripts/agent_setup.py",
		"deploy/hermes/runtime.py",
		"deploy/operator/compose.operator.yaml",
		"deploy/operator/config.operator.example.json",
		"scripts/observability_setup.py",
		"scripts/observability_preflight.py",
		"scripts/observability-up.sh",
		"deploy/observability/compose.standalone.yaml",
		"deploy/observability/grafana/dashboards/app-overview.json",
		"deploy/observability/compose.app-metrics.yaml",
	} {
		if info, err := os.Stat(filepath.Join(dir, path)); err != nil || info.Size() == 0 {
			t.Errorf("%s: %v", path, err)
		}
	}
}

func TestComposeFilesFollowComposeFile(t *testing.T) {
	cases := []struct {
		value string
		want  string
	}{
		{"", "docker-compose.yaml"},
		{"docker-compose.yaml:deploy/operator/compose.operator.yaml", "docker-compose.yaml,deploy/operator/compose.operator.yaml"},
		{" docker-compose.yaml :", "docker-compose.yaml"},
	}
	for _, tc := range cases {
		values := envfile.New()
		values.Set("COMPOSE_FILE", tc.value)
		if got := strings.Join(ComposeFiles(values), ","); got != tc.want {
			t.Errorf("%q: got %s", tc.value, got)
		}
	}
	if got := ComposeFiles(nil); len(got) != 1 {
		t.Errorf("no settings: %v", got)
	}
}

func TestApplyLeavesMonitoringFilesFromANewerInstaller(t *testing.T) {
	dir := t.TempDir()
	rules := filepath.Join(dir, "deploy", "observability", "prometheus.yml")
	if err := os.MkdirAll(filepath.Dir(rules), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(rules, []byte("newer"), 0o644); err != nil {
		t.Fatal(err)
	}
	cfg := Defaults(dir)
	cfg.KeepMonitoringFiles = true

	if err := Apply(loadManifest(t), cfg, nil); err != nil {
		t.Fatal(err)
	}

	if data, _ := os.ReadFile(rules); string(data) != "newer" {
		t.Fatalf("prometheus.yml rewritten: %q", data)
	}
	if _, err := os.Stat(filepath.Join(dir, "docker-compose.yaml")); err != nil {
		t.Fatal("the rest of the installation must still be written")
	}
}

func TestEnvKeepsMonitoringNetworksInTheirOwnSection(t *testing.T) {
	m := loadManifest(t)
	values := envfile.New()
	values.Set("OBS_APP_METRICS_NETWORK", "crate-observability_app-metrics")
	rendered := envfile.Render(values, EnvHeader, Sections(m))
	if !strings.Contains(rendered, "# Monitoring\nOBS_APP_METRICS_NETWORK=") {
		t.Fatalf("rendered:\n%s", rendered)
	}
}
