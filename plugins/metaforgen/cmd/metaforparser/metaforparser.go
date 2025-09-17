package metaforparser

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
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
func RunPythonParser(filePath string) ([]byte, error) {
	mainPy, err := getMainPyPath()
	if err != nil {
		return nil, err
	}

	cleanPath := filepath.Clean(filePath)
	if _, err := os.Stat(cleanPath); os.IsNotExist(err) {
		return nil, fmt.Errorf("file does not exist: %s", cleanPath)
	}

	cmd := exec.Command("python3", mainPy, cleanPath)
	output, err := cmd.CombinedOutput()
	if err != nil {
		return output, fmt.Errorf("command failed: %v\nOutput: %s", err, string(output))
	}

	return output, nil
}
