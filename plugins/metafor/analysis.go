package metafor

import (
	"errors"
	"go/ast"
	"strings"

	"github.com/blueprint-uservices/blueprint/plugins/golang/goparser"
)

type DownstreamCall struct {
	ServiceName  string
	MethodName   string
	BlockingType string
}

var (
	BLOCKED_WAIT      = "BLOCKED_WAIT"
	UNBLOCKED_NO_WAIT = "UNBLOCKED_NO_WAIT"
	UNBLOCKED_WAIT    = "UNBLOCKED_WAIT"
)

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

func FindDownstreamCalls(fields map[string]*goparser.ParsedField, body *ast.BlockStmt, receiver *ast.FieldList) ([]DownstreamCall, error) {
	downStreamCalls := []DownstreamCall{}
	if receiver == nil {
		return []DownstreamCall{}, nil
	}
	if body == nil || fields == nil {
		return []DownstreamCall{}, errors.New("field and body cannot be nil")
	}
	receiverIdentifier := receiver.List[0].Names[0]
	// fieldNames := make([]string, 0)

	// for k, _ := range fields {
	// 	fieldNames = append(fieldNames, k)
	// }

	ast.PreorderStack(body, nil, func(n ast.Node, stack []ast.Node) bool {
		//If the function call looks like a.serviceB.Bar(ctx), consider it to be a [BlockingTypes.BLOCKED_WAIT] call
		if decl, ok := n.(*ast.CallExpr); ok {
			if methodCall, ok := decl.Fun.(*ast.SelectorExpr); ok {
				methodName := methodCall.Sel.Name
				if fieldSelector, ok := methodCall.X.(*ast.SelectorExpr); ok {
					//If the function call is of the form [receiver].[fieldSelector].[methodName], then add it to the list of DownStreamCalls
					if receiver, ok := fieldSelector.X.(*ast.Ident); ok && receiver.Name == receiverIdentifier.Name {
						typeName := strings.Split(fields[fieldSelector.Sel.Name].GetType(), ".")
						downStreamCalls = append(downStreamCalls, DownstreamCall{
							ServiceName:  typeName[len(typeName)-1],
							MethodName:   methodName,
							BlockingType: BLOCKED_WAIT,
						})
						return false
					}
				}
			}
		}
		//If the function call looks like go a.serviceB.Bar(ctx), consider it to be a [BlockingTypes.UNBLOCKED_NO_WAIT] call
		if decl, ok := n.(*ast.GoStmt); ok {
			if methodCall, ok := decl.Call.Fun.(*ast.SelectorExpr); ok {
				methodName := methodCall.Sel.Name
				if fieldSelector, ok := methodCall.X.(*ast.SelectorExpr); ok {
					//If the function call is of the form [receiver].[fieldSelector].[methodName], then add it to the list of DownStreamCalls
					if receiver, ok := fieldSelector.X.(*ast.Ident); ok && receiver.Name == receiverIdentifier.Name {
						typeName := strings.Split(fields[fieldSelector.Sel.Name].GetType(), ".")
						downStreamCalls = append(downStreamCalls, DownstreamCall{
							ServiceName:  typeName[len(typeName)-1],
							MethodName:   methodName,
							BlockingType: UNBLOCKED_NO_WAIT,
						})
						return false
					}
				}
			}
		}
		//There isn't a simple pattern to look for in the case of UNBLOCKED_WAIT calls that immediately comes to mind.
		//If the current node is not a CallExpr or GoStmt, keep traversing regardless incase there's  lying at a deeper level.
		return true
	})
	return downStreamCalls, nil
}

// https://github.com/Blueprint-uServices/blueprint/compare/main...workflow_method_impls
