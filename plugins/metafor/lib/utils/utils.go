package utils

import (
	"fmt"
	"regexp"
	"strings"
	"unicode"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"
)

var titleCaser = cases.Title(language.English)

func ToTitle(name string) string {
	return titleCaser.String(name)
}
func ExtractDependencies(cfg config.MetaforConfig) map[string][]string {
	depGraph := make(map[string][]string)

	for _, server := range cfg.Servers {
		serviceName := fmt.Sprintf("svc%s", server.Name)
		seen := map[string]struct{}{}

		for _, apiCfg := range server.APIs {
			for _, ds := range apiCfg.DownstreamServices {
				targetService := fmt.Sprintf("svc%s", ds.Target)
				if targetService == "" || targetService == serviceName {
					continue
				}
				// Avoid duplicate dependencies
				if _, exists := seen[targetService]; !exists {
					depGraph[serviceName] = append(depGraph[serviceName], targetService)
					seen[targetService] = struct{}{}
				}
			}
		}
	}

	return depGraph
}
func ExtractServerConfig(cfg config.MetaforConfig) map[string]map[string]int {
	RTGraph := make(map[string]map[string]int)

	for _, server := range cfg.Servers {
		serviceName := fmt.Sprintf("svc%s", server.Name)
		seen := map[string]struct{}{}
		RTGraph[serviceName] = make(map[string]int)
		RTGraph[serviceName]["threadpool"] = int(server.ThreadPool)
		RTGraph[serviceName]["queue_size"] = int(server.QueueSize)

		for _, apiCfg := range server.APIs {

			for _, ds := range apiCfg.DownstreamServices {
				targetService := fmt.Sprintf("svc%s", ds.Target)
				if targetService == "" || targetService == serviceName {
					continue
				}
				// Avoid duplicate parameters. Only store the first retry/timeout pair you spot. Apply it across the whole client server
				if _, exists := seen[targetService]; !exists {
					RTGraph[serviceName]["retry"] = apiCfg.Retry
					RTGraph[serviceName]["timeout"] = apiCfg.Retry

					seen[targetService] = struct{}{}
				}
			}
		}
	}
	return RTGraph
}

// Reserved Windows filenames (case-insensitive, up to first dot)
var reservedWindows = map[string]bool{
	"CON":  true,
	"PRN":  true,
	"AUX":  true,
	"NUL":  true,
	"COM1": true, "COM2": true, "COM3": true, "COM4": true, "COM5": true, "COM6": true, "COM7": true, "COM8": true, "COM9": true,
	"LPT1": true, "LPT2": true, "LPT3": true, "LPT4": true, "LPT5": true, "LPT6": true, "LPT7": true, "LPT8": true, "LPT9": true,
}

// Valid characters for a path element: ASCII letters, digits, '-', '.', '_', '~'
var validElement = regexp.MustCompile(`^[A-Za-z0-9._\-~]+$`)

// Check if a module path is valid according to Go module path rules
func IsValidModulePath(path string) bool {
	if path == "" || strings.HasPrefix(path, "/") || strings.HasSuffix(path, "/") {
		return false
	}

	elems := strings.Split(path, "/")
	for _, e := range elems {
		if e == "" {
			return false // no empty elements
		}
		if !validElement.MatchString(e) {
			return false
		}
		if strings.HasPrefix(e, ".") || strings.HasSuffix(e, ".") {
			return false
		}

		// Check prefix up to first dot
		prefix := e
		if idx := strings.IndexRune(e, '.'); idx != -1 {
			prefix = e[:idx]
		}

		// Windows reserved name check (case-insensitive)
		if reservedWindows[strings.ToUpper(prefix)] {
			return false
		}

		// Must not end with ~ followed by digits (before dot)
		if strings.HasSuffix(prefix, "~") {
			return false
		}
		if matched, _ := regexp.MatchString(`~\d+$`, prefix); matched {
			return false
		}
	}

	return true
}

var keywords = map[string]bool{
	"break": true, "default": true, "func": true, "interface": true, "select": true,
	"case": true, "defer": true, "go": true, "map": true, "struct": true,
	"chan": true, "else": true, "goto": true, "package": true, "switch": true,
	"const": true, "fallthrough": true, "if": true, "range": true, "type": true,
	"continue": true, "for": true, "import": true, "return": true, "var": true,
}

// isValidFuncName checks if a string is a valid Go function name
func IsValidExportableFuncName(name string) bool {
	if !validElement.MatchString(name) {
		return false
	}

	// Check if it's a keyword
	if keywords[name] {
		return false
	}
	// First letter must be uppercase (exported)
	if !unicode.IsUpper(rune(name[0])) {
		return false
	}

	return true
}
