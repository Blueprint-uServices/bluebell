package metaforparser

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"

	"github.com/blueprint-uservices/bluebell/plugins/metafor/lib/config"
)

// getMainPyPath returns the absolute path to main.py located in the same directory as this Go file
func getMainPyPath() (string, error) {
	_, currentFile, _, ok := runtime.Caller(0)
	if !ok {
		return "", fmt.Errorf("unable to get current file path")
	}

	dir := filepath.Dir(currentFile)
	mainPy := filepath.Join(dir, "main.py")
	return mainPy, nil
}

// RunPythonParser executes the Python parser command with the given file path
func ParseIntoConfig(filePath string) (config.SystemConfig, error) {
	mainPy, err := getMainPyPath()
	if err != nil {
		return config.SystemConfig{}, err
	}

	cleanPath := filepath.Clean(filePath)
	if _, err := os.Stat(cleanPath); os.IsNotExist(err) {
		return config.SystemConfig{}, fmt.Errorf("file does not exist: %s", cleanPath)
	}

	cmd := exec.Command("python3", mainPy, cleanPath)
	output, err := cmd.CombinedOutput()
	if err != nil {
		return config.SystemConfig{}, fmt.Errorf("command failed: %v\nOutput: %s", err, string(output))
	}

	return config.LoadConfigFromByte(output)
}
