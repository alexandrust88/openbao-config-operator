/*
Copyright 2026.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
*/

package v1alpha1

import (
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	commonv1alpha1 "github.com/alexandrust88/openbao-config-operator/api/common/v1alpha1"
)

// +kubebuilder:validation:XValidation:rule="self.mountPath == oldSelf.mountPath",message="mountPath is immutable"
// +kubebuilder:validation:XValidation:rule="self.allowAnyAddress",message="allowAnyAddress must acknowledge bypassing allowed and excluded CIDRs"

// spec selects SSH OTP roles that may issue credentials for any IP address.
type SSHZeroAddressConfigSpec struct {
	commonv1alpha1.ResourceSpec `json:",inline"`

	// mountPath is the SSH secrets engine path. Immutable. Defaults to ssh.
	// +kubebuilder:default=ssh
	// +kubebuilder:validation:MinLength=1
	// +kubebuilder:validation:MaxLength=128
	// +kubebuilder:validation:Pattern=`^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$`
	// +optional
	MountPath string `json:"mountPath,omitempty"`

	// allowAnyAddress acknowledges that the listed roles bypass both allowed and excluded CIDRs. Must be true.
	// +required
	AllowAnyAddress bool `json:"allowAnyAddress"`

	// roles lists existing OpenBao SSH role names, not Kubernetes resource names. Delete this configuration with deletionPolicy Delete to restore each role's CIDR restrictions.
	// +kubebuilder:validation:MinItems=1
	// +kubebuilder:validation:MaxItems=64
	// +kubebuilder:validation:items:MinLength=1
	// +kubebuilder:validation:items:MaxLength=128
	// +kubebuilder:validation:items:Pattern=`^[A-Za-z0-9_.@-]+$`
	// +listType=set
	// +required
	Roles []string `json:"roles"`
}

// status is the observed state of the SSH zero-address configuration.
type SSHZeroAddressConfigStatus struct {
	commonv1alpha1.ResourceStatus `json:",inline"`

	// grantedGeneration is the metadata.generation whose roles were all on the OpenBao list at the last successful reconcile. While it equals metadata.generation, a role that leaves the list, for example because the role was deleted, is not added again; change the spec to grant it again.
	// +optional
	GrantedGeneration int64 `json:"grantedGeneration,omitempty"`
}

// +kubebuilder:object:root=true
// +kubebuilder:subresource:status
// +kubebuilder:resource:categories=obco;obco-secrets
// +kubebuilder:printcolumn:name="Ready",type=string,JSONPath=`.status.conditions[?(@.type=="Ready")].status`
// +kubebuilder:printcolumn:name="Synced",type=string,JSONPath=`.status.conditions[?(@.type=="Synced")].status`
// +kubebuilder:printcolumn:name="Age",type=date,JSONPath=`.metadata.creationTimestamp`

// SSHZeroAddressConfig manages the IP-address bypass list at <mount>/config/zeroaddress. Access to the selected roles must be restricted by OpenBao policies.
//
// Example:
//
//	spec:
//	  connectionRef:
//	    name: openbao
//	  mountPath: ssh
//	  allowAnyAddress: true
//	  roles: [emergency-otp]
type SSHZeroAddressConfig struct {
	metav1.TypeMeta `json:",inline"`

	// +optional
	metav1.ObjectMeta `json:"metadata,omitzero"`

	// +required
	Spec SSHZeroAddressConfigSpec `json:"spec"`

	// +optional
	Status SSHZeroAddressConfigStatus `json:"status,omitzero"`
}

// GetResourceSpec implements commonv1alpha1.Managed.
func (c *SSHZeroAddressConfig) GetResourceSpec() *commonv1alpha1.ResourceSpec {
	return &c.Spec.ResourceSpec
}

// GetResourceStatus implements commonv1alpha1.Managed.
func (c *SSHZeroAddressConfig) GetResourceStatus() *commonv1alpha1.ResourceStatus {
	return &c.Status.ResourceStatus
}

// +kubebuilder:object:root=true

// SSHZeroAddressConfigList contains a list of SSHZeroAddressConfig.
type SSHZeroAddressConfigList struct {
	metav1.TypeMeta `json:",inline"`
	metav1.ListMeta `json:"metadata,omitzero"`
	Items           []SSHZeroAddressConfig `json:"items"`
}

func init() {
	SchemeBuilder.Register(&SSHZeroAddressConfig{}, &SSHZeroAddressConfigList{})
}
