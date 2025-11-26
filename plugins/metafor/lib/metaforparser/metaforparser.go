package metaforparser

import (
	"fmt"
	"log"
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
func ParseIntoConfig(filePath string) (config.MetaforConfig, error) {

	log.Println("Parsing Into Config")

	mainPy, err := getMainPyPath()
	if err != nil {
		return config.MetaforConfig{}, err
	}
	log.Println(filePath)
	cmd := exec.Command("python3", mainPy, filePath)
	output, err := cmd.CombinedOutput()

	if err != nil {
		return config.MetaforConfig{}, fmt.Errorf("command failed: %v\nOutput: %s", err, string(output))
	}

	return config.LoadConfigFromByte(output)
}
