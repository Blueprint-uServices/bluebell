package metafor

import (
	"errors"
	"go/ast"

	"github.com/blueprint-uservices/blueprint/plugins/golang/goparser"
)

type DownstreamCall struct {
	ServiceName string
	MethodName  string
}

func findDownstreamCalls(fields map[string]*goparser.ParsedField, body *ast.BlockStmt, receiver *ast.FieldList) ([]DownstreamCall, error) {
	// TODO: Parse the `body` to find all the downstream calls made by this function
	return []DownstreamCall{}, errors.New("Not implemented")
}
