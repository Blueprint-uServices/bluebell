package metafor

import (
	"errors"
	"fmt"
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

func FindDownstreamCalls(fields map[string]*goparser.ParsedField, body *ast.BlockStmt, receiver *ast.FieldList) ([]DownstreamCall, error) {
	if receiver == nil {
		return []DownstreamCall{}, nil
	}
	if body == nil || fields == nil {
		return []DownstreamCall{}, errors.New("field and body cannot be nil")
	}
	// TODO: Parse the `body` to find all the downstream calls made by this function
	//parse the body,
	identifier := receiver.List[0].Names[0] //Receiver is the user defined name of the this pointer (a * ServiceA)
	fmt.Println(identifier)

	// fields[""].Type //What are the fields of a?
	//What are the methods being called on the fields of A
	//Pattern match for receiver.FieldName.Methodcall()
	fieldNames := make([]string, 0)

	for k, _ := range fields {
		fieldNames = append(fieldNames, k)
	}
	fmt.Println(fieldNames[len(body.List)-1])

	return []DownstreamCall{}, errors.New("Not implemented")
}

// https://github.com/Blueprint-uServices/blueprint/compare/main...workflow_method_impls
