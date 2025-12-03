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

// Returns the list of all downstream calls made by the method body of the struct.
// @param fields: Map of all fields and its parsed information
// @param body: Method body in go ast form
// @param receiver: Information of the receiver for the method implementation
// Example:
//
//	type ServiceA struct {
//	   serviceB ServiceB
//	}
//
//	func (a * ServiceA) Foo(ctx context.Context) error {
//	   return a.serviceB.Bar(ctx)
//	}
//
// Output: []DownstreamCall{{ServiceName: ServiceB, MethodName: Bar}}
func findDownstreamCalls(fields map[string]*goparser.ParsedField, body *ast.BlockStmt, receiver *ast.FieldList) ([]DownstreamCall, error) {
	// TODO: Parse the `body` to find all the downstream calls made by this function
	return []DownstreamCall{}, errors.New("Not implemented")
}
